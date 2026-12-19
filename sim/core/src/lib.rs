//! The simulation's hourly day loop (`day_kernel` in sim.py) in Rust: one day for every person and household.
//!
//! The same rules and the same random numbers as the numba kernel: every household draws from its own SplitMix64
//! stream (seeded by the day's seed and the household index), so the two give the same results, and households can be
//! run in parallel (rayon). Only the order in which floating-point sums are added differs.

use numpy::{PyReadonlyArray1, PyReadwriteArray1, PyReadwriteArray2, PyReadwriteArray3};
use pyo3::prelude::*;
use rayon::prelude::*;

const GOLDEN: u64 = 0x9E37_79B9_7F4A_7C15;

/// SplitMix64: the household's random stream (mirrors `_rng_*` in sim.py)
struct Rng(u64);

impl Rng {
    fn new(seed: u64, h: u64) -> Self {
        Rng(seed.wrapping_mul(GOLDEN) ^ h.wrapping_mul(0xD1B5_4A32_D192_ED03))
    }
    fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(GOLDEN);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }
    /// uniform in [0, 1)
    fn random(&mut self) -> f64 {
        (self.next_u64() >> 11) as f64 * (1.0 / 9_007_199_254_740_992.0)
    }
    /// standard normal (Box-Muller, one value per call)
    fn normal(&mut self) -> f64 {
        let u1 = 1.0 - self.random();
        let u2 = self.random();
        (-2.0 * u1.ln()).sqrt() * (2.0 * std::f64::consts::PI * u2).cos()
    }
}

/// a block of the day at an activity (`_blk` in sim.py)
fn blk(act: &mut [i64; 24], trips: &mut [i64; 24], dep: f64, tv: f64, s: f64, length: f64, code: i64) {
    let e = s + length;
    let back = e.rem_euclid(24.0);
    let d = dep.rem_euclid(24.0);
    for k in 0..24 {
        let h = k as f64 + 0.5;
        if (h >= s && h < e) || (h + 24.0 >= s && h + 24.0 < e) {
            act[k] = code;
        } else if (h >= d && h < d + tv) || (h >= back && h < back + tv) {
            act[k] = 2;
        }
    }
    trips[(d as i64).rem_euclid(24) as usize] += 1;
    trips[(back as i64).rem_euclid(24) as usize] += 1;
}

/// what one thread adds up: the district tables
struct Acc {
    kw: Vec<f64>,
    act: Vec<f64>,
    trips: Vec<f64>,
    grid: Vec<f64>,
    solar: Vec<f64>,
    bat: Vec<f64>,
    hh: Vec<(usize, [f64; 5])>,
}

impl Acc {
    fn new(nd: usize) -> Self {
        Acc { kw: vec![0.0; nd * 24], act: vec![0.0; nd * 24 * 7], trips: vec![0.0; nd * 24 * 4], grid: vec![0.0; nd * 24],
              solar: vec![0.0; nd * 24], bat: vec![0.0; nd * 24], hh: Vec::new() }
    }
    fn add(mut self, o: Acc) -> Acc {
        for (a, b) in self.kw.iter_mut().zip(o.kw) { *a += b; }
        for (a, b) in self.act.iter_mut().zip(o.act) { *a += b; }
        for (a, b) in self.trips.iter_mut().zip(o.trips) { *a += b; }
        for (a, b) in self.grid.iter_mut().zip(o.grid) { *a += b; }
        for (a, b) in self.solar.iter_mut().zip(o.solar) { *a += b; }
        for (a, b) in self.bat.iter_mut().zip(o.bat) { *a += b; }
        self.hh.extend(o.hh);
        self
    }
}

/// One day for all households; the arguments and outputs are those of `day_kernel` in sim.py.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn day_kernel(
    seed: u64, dtype: i64, school_on: bool, heat: f64,
    hstart: PyReadonlyArray1<i64>, order: PyReadonlyArray1<i64>, pdist: PyReadonlyArray1<i64>, pw: PyReadonlyArray1<f64>,
    emp: PyReadonlyArray1<bool>, gov: PyReadonlyArray1<bool>, p_att: PyReadonlyArray1<f64>, shift_p: PyReadonlyArray1<f64>,
    shift_draw: PyReadonlyArray1<f64>, commute: PyReadonlyArray1<f64>, student: PyReadonlyArray1<bool>,
    wake: PyReadonlyArray1<f64>, sleep: PyReadonlyArray1<f64>, age: PyReadonlyArray1<i64>, away: PyReadonlyArray1<bool>,
    mode: PyReadonlyArray1<i64>, air: PyReadonlyArray1<f64>, scale: PyReadonlyArray1<f64>, hdist: PyReadonlyArray1<i64>,
    hw: PyReadonlyArray1<f64>,
    kw_base: f64, kw_awake: f64, kw_evening: f64, kw_air_night: f64, kw_air_day: f64, err_worker: f64, err_other: f64,
    kwp: PyReadonlyArray1<f64>, sol: PyReadonlyArray1<f64>, ongrid: PyReadonlyArray1<f64>, bat: PyReadonlyArray1<f64>,
    bat_kw: f64, bat_eff: f64, bat_from: i64, bat_to: i64, bat_grid: bool,
    mut hh_kw: PyReadwriteArray1<f64>, mut hh_imp: PyReadwriteArray1<f64>, mut hh_exp: PyReadwriteArray1<f64>,
    mut hh_imp0: PyReadwriteArray1<f64>, mut hh_exp0: PyReadwriteArray1<f64>,
    mut dist_kw: PyReadwriteArray2<f64>, mut dist_act: PyReadwriteArray3<f64>, mut dist_trips: PyReadwriteArray3<f64>,
    mut dist_grid: PyReadwriteArray2<f64>, mut dist_solar: PyReadwriteArray2<f64>, mut dist_bat: PyReadwriteArray2<f64>,
) -> PyResult<()> {
    let hstart = hstart.as_slice()?; let order = order.as_slice()?; let pdist = pdist.as_slice()?; let pw = pw.as_slice()?;
    let emp = emp.as_slice()?; let gov = gov.as_slice()?; let p_att = p_att.as_slice()?; let shift_p = shift_p.as_slice()?;
    let shift_draw = shift_draw.as_slice()?; let commute = commute.as_slice()?; let student = student.as_slice()?;
    let wake = wake.as_slice()?; let sleep = sleep.as_slice()?; let age = age.as_slice()?; let away = away.as_slice()?;
    let mode = mode.as_slice()?; let air = air.as_slice()?; let scale = scale.as_slice()?; let hdist = hdist.as_slice()?;
    let hw = hw.as_slice()?; let kwp = kwp.as_slice()?; let sol = sol.as_slice()?; let ongrid = ongrid.as_slice()?;
    let bat = bat.as_slice()?;
    let nd = dist_kw.as_array().shape()[0];
    let n_hh = hstart.len() - 1;

    let acc = (0..n_hh).into_par_iter().fold(|| Acc::new(nd), |mut a, h| {
        let mut rng = Rng::new(seed, h as u64);
        let mut act = [0i64; 24];
        let mut trips = [0i64; 24];
        let mut awake_c = [0f64; 24];
        let mut any_c = [0f64; 24];
        for j in hstart[h] as usize..hstart[h + 1] as usize {
            let i = order[j] as usize;
            for k in 0..24 {
                let hr = k as f64 + 0.5;
                act[k] = if hr >= wake[i] && hr < sleep[i] { 1 } else { 0 };
                trips[k] = 0;
            }
            if away[i] {
                act = [6; 24];
            } else {
                let works = emp[i] && rng.random() < p_att[i];
                if works {
                    let st = if shift_draw[i] < shift_p[i] {
                        if shift_draw[i] < shift_p[i] / 2.0 { 15.0 } else { 23.0 }
                    } else {
                        (if gov[i] { 7.0 } else { 7.5 }) + 0.25 * rng.normal()
                    };
                    let ln = if gov[i] { 7.5 } else { 9.0 };
                    blk(&mut act, &mut trips, st - commute[i], commute[i], st, ln, 3);
                }
                if school_on && student[i] {
                    let c = commute[i].min(0.4);
                    blk(&mut act, &mut trips, 7.0 - c, c, 7.0, 6.0, 4);
                }
                if age[i] >= 12 {
                    let p = (if works { err_worker } else { err_other }) * (if dtype == 1 { 1.3 } else { 1.0 });
                    if rng.random() < p {
                        let r = rng.random();
                        let t0 = if works { 17.5 + 2.0 * r } else if r < 0.6 { 9.0 + 5.0 * r } else { 15.5 + 3.0 * (r - 0.6) / 0.4 };
                        if act[(t0 as usize).min(23)] <= 1 {
                            blk(&mut act, &mut trips, t0, 0.25, t0 + 0.25, 1.25, 5);
                        }
                    }
                }
            }
            let pd = pdist[i] as usize; let w = pw[i]; let m = mode[i] as usize;
            for k in 0..24 {
                let x = act[k];
                if x == 1 { awake_c[k] += 1.0; }
                if x <= 1 { any_c[k] += 1.0; }
                a.act[(pd * 24 + k) * 7 + x as usize] += w;
                if trips[k] > 0 { a.trips[(pd * 24 + k) * 4 + m] += w * trips[k] as f64; }
            }
        }
        let hd = hdist[h] as usize;
        let (mut tot, mut imp, mut exp, mut imp0, mut exp0, mut soc) = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0);
        for k in 0..24 {
            let hr = k as f64 + 0.5;
            let ev = if (18.0..23.0).contains(&hr) { 1.0 } else { 0.0 };
            let nt = if hr >= 22.0 || hr < 6.0 { 1.0 } else { 0.0 };
            let hot = if (13.0..22.0).contains(&hr) { 1.0 } else { 0.0 };
            let mut kw = kw_base + kw_awake * awake_c[k].min(4.0) + if awake_c[k] > 0.0 { kw_evening * ev } else { 0.0 };
            if air[h] > 0.0 {
                kw += heat * ((if any_c[k] > 0.0 { kw_air_night * nt } else { 0.0 }) + (if awake_c[k] > 0.0 { kw_air_day * hot } else { 0.0 }));
            }
            kw *= scale[h];
            tot += kw;
            a.kw[hd * 24 + k] += kw * hw[h];
            if ongrid[h] > 0.0 {
                let gen = kwp[h] * sol[k];
                let mut net = kw - gen;
                if net > 0.0 { imp0 += net; } else { exp0 -= net; }
                let mut b = 0.0;
                if bat[h] > 0.0 {
                    let kk = k as i64;
                    if bat_grid && kk >= bat_from && kk < bat_to {
                        b = bat_kw.min(soc / (bat_to - kk) as f64); soc -= b;
                    } else if net < 0.0 {
                        let c = (-net).min(bat_kw).min((bat[h] - soc) / bat_eff);
                        soc += c * bat_eff; b = -c;
                    } else if !bat_grid && kk >= bat_from {
                        b = net.min(bat_kw).min(soc); soc -= b;
                    }
                    net += -b;
                }
                if net > 0.0 { imp += net; } else { exp -= net; }
                a.grid[hd * 24 + k] += net * hw[h];
                a.solar[hd * 24 + k] += gen * hw[h];
                a.bat[hd * 24 + k] += b * hw[h];
            }
        }
        a.hh.push((h, [tot, imp, exp, imp0, exp0]));
        a
    }).reduce(|| Acc::new(nd), Acc::add);

    let (k, ia, it, g, so, b) = (dist_kw.as_slice_mut()?, dist_act.as_slice_mut()?, dist_trips.as_slice_mut()?,
                                 dist_grid.as_slice_mut()?, dist_solar.as_slice_mut()?, dist_bat.as_slice_mut()?);
    for (x, y) in k.iter_mut().zip(&acc.kw) { *x += y; }
    for (x, y) in ia.iter_mut().zip(&acc.act) { *x += y; }
    for (x, y) in it.iter_mut().zip(&acc.trips) { *x += y; }
    for (x, y) in g.iter_mut().zip(&acc.grid) { *x += y; }
    for (x, y) in so.iter_mut().zip(&acc.solar) { *x += y; }
    for (x, y) in b.iter_mut().zip(&acc.bat) { *x += y; }
    let (o0, o1, o2, o3, o4) = (hh_kw.as_slice_mut()?, hh_imp.as_slice_mut()?, hh_exp.as_slice_mut()?, hh_imp0.as_slice_mut()?, hh_exp0.as_slice_mut()?);
    for (h, v) in acc.hh {
        o0[h] = v[0]; o1[h] = v[1]; o2[h] = v[2]; o3[h] = v[3]; o4[h] = v[4];
    }
    Ok(())
}

#[pymodule]
fn simcore(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(day_kernel, m)?)?;
    Ok(())
}

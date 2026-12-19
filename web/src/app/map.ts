import { ChangeDetectionStrategy, Component, ElementRef, OnDestroy, afterNextRender, computed, effect, inject, signal, viewChild } from '@angular/core';
import type { Map as MlMap, MapMouseEvent, Popup, GeoJSONSource, VectorTileSource } from 'maplibre-gl';
import { HttpClient } from '@angular/common/http';
import { Subscription } from 'rxjs';
import { Store } from './store';
import { colorScale, formatValue, hourlyValue, matchExpression, periodLabel } from './metrics';
import { Traffic, TrafficRoad, hourShares, CONFLICT_KM } from './vehicles';
import { TripsResponse, nearOthers, tripPosition } from './trips';
import { CarsResponse, carState } from './cars';
import { decodeCars } from './arrow';
import { Fleet, FleetState, Homes, decodeFleet, decodeHomes, fleetAt } from './gpu-layer';
import { Buildings, buildingClasses, decodeBuildings, incomeColor } from './map3d';
import { BIKE_CLASSES, DEST_KEY_EXPR, DEST_KIND, DEST_KINDS, badge, destKey, vcLabel } from './destinations';
import { diffStates } from './feature-state';

/** guess: people walking or cycling on the road per car trip (the simulation has no walking trips yet) */
const WALK_PER_CAR_TRIP = 0.3;
/** 1 second on screen = 1 minute on the road */
const SIM_HOURS_PER_SECOND = 1 / 60;

const SURINAME_BOUNDS: [number, number, number, number] = [-58.1, 1.8, -53.9, 6.05];
const PARAMARIBO: [number, number] = [-55.2, 5.83];
/** households live inside this box: a request for trips or cars never needs to reach further */
const DATA_BOX: [number, number, number, number] = [-58.2, 1.7, -53.8, 6.2];
/** how often the numbers under the moving traffic are refreshed in the legend (the dots move every frame) */
const STATS_MS = 500;

/** the map's view plus a margin, clipped to the country, as an API bbox */
export function viewBox(w: number, s: number, e: number, n: number, margin: number): string {
  const mx = (e - w) * margin, my = (n - s) * margin;
  return [Math.max(w - mx, DATA_BOX[0]), Math.max(s - my, DATA_BOX[1]), Math.min(e + mx, DATA_BOX[2]), Math.min(n + my, DATA_BOX[3])]
    .map((x) => x.toFixed(4)).join(',');
}
/** from this zoom every car of the households in view is drawn with its own day plan */
export const DAY_ZOOM = 13;

/** MapLibre map: resorts coloured by the chosen metric, districts by the hourly metric, roads and households as vector tiles. */
@Component({
  selector: 'app-map',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<div #box class="map" data-testid="map" [attr.data-ready]="ready()"></div>
    @if (error()) { <div class="map-error">{{ error() }}</div> }`,
  styles: `:host { display: block; position: relative; height: 100%; }
    .map { position: absolute; inset: 0; }
    .map-error { position: absolute; inset: 0; display: grid; place-items: center; color: #6b7280; }`,
})
export class MapView implements OnDestroy {
  private readonly store = inject(Store);
  private readonly box = viewChild.required<ElementRef<HTMLDivElement>>('box');
  readonly ready = signal(false);
  readonly error = signal('');
  private map?: MlMap;
  private popup?: Popup;
  private readonly traffic = signal<Traffic | null>(null);
  private readonly trips = signal<TripsResponse | null>(null);
  private readonly cars = signal<CarsResponse | null>(null);
  // every home and every car on the graphics card (deck.gl)
  private deck?: { setProps(p: object): void };
  private deckLayers?: { Scatterplot: new (p: object) => unknown; Column: new (p: object) => unknown; Hexagon: new (p: object) => unknown };
  private readonly buildings = signal<Buildings | null>(null);
  private buildingCls?: ReturnType<typeof buildingClasses>;
  private readonly homes = signal<Homes | null>(null);
  private readonly fleet = signal<Fleet | null>(null);
  private fleetState?: FleetState;
  private homesPos?: Float32Array;
  private fleetReq?: { unsubscribe(): void };
  private readonly http = inject(HttpClient);
  private carsReq?: Subscription;
  private tripsReq?: Subscription;
  private loadingTraffic = false;
  private frame = 0;
  private simHours = 0;
  private lastTick = 0;
  /** people there this hour and vehicles arriving per day, per destination id (for the hover box) */
  private readonly destPeople = new Map<number, readonly number[]>();
  /** feature state on the map now, so an hour only touches the roads that changed */
  private readonly roadState = new Map<number, readonly number[]>();
  private lastStats = 0;
  private resize?: ResizeObserver;
  /** bumped when the map stops moving, so dots are placed for the new view */
  private readonly view = signal(0);

  private visibleRoads(t: Traffic): Set<number> | undefined {
    const b = this.map?.getBounds();
    return b ? t.inBox([b.getWest(), b.getSouth(), b.getEast(), b.getNorth()]) : undefined;
  }

  /** colour per resort for an area metric */
  private readonly resortFill = computed(() => {
    const m = this.store.metric();
    const scale = colorScale(this.store.colorDomain(), m);
    return new Map(this.store.mapAreas().filter((a) => a.level === 'resort').map((a) => [a.area_id, scale(Number(a[m.key]))]));
  });

  /** value and colour per district for an hourly metric at the chosen hour */
  readonly districtValues = computed(() => {
    const m = this.store.metric();
    if (!m.hourly) return new Map<string, number>();
    const hh = new Map(this.store.areas.value().filter((a) => a.level === 'district').map((a) => [a.district, a.households]));
    const rows = this.store.hourly.value().filter((r) => r.hour === this.store.hour());
    return new Map(rows.map((r) => [r.district, hourlyValue(r, m.key, hh.get(r.district) ?? 0)]));
  });

  constructor() {
    afterNextRender(() => void this.init());
    effect(() => {
      const m = this.store.metric();
      const resortFill = this.resortFill();
      const dv = this.districtValues();
      if (!this.ready() || !this.map) return;
      const map = this.map;
      map.setPaintProperty('resort-fill', 'fill-color', matchExpression('area_id', resortFill) as never);
      const scale = colorScale(this.store.colorDomain(), m);   // classes over the whole day: colours change with the hour
      map.setPaintProperty('district-fill', 'fill-color', matchExpression('district', new Map([...dv].map(([d, v]) => [d, scale(v)]))) as never);
      map.setLayoutProperty('district-fill', 'visibility', m.hourly ? 'visible' : 'none');
      map.setLayoutProperty('resort-fill', 'visibility', m.hourly || this.store.showDots() ? 'none' : 'visible');
    });
    effect(() => {
      const dots = this.store.showDots();
      const roads = this.store.roads();
      const hourly = this.store.metric().hourly;
      if (!this.ready() || !this.map) return;
      this.map.setLayoutProperty('households', 'visibility', dots ? 'visible' : 'none');
      this.map.setLayoutProperty('resort-fill', 'visibility', dots || hourly ? 'none' : 'visible');
      this.map.setLayoutProperty('roads', 'visibility', roads === 'off' ? 'none' : 'visible');
      this.map.setPaintProperty('roads', 'line-color', (roads === 'traffic'
        ? ['interpolate', ['linear'], ['coalesce', ['feature-state', 'day'], 0], 0, '#fde68a', 5000, '#f59e0b', 15000, '#dc2626', 30000, '#7f1d1d']
        : roads === 'jams'
          // v/c this hour from the traffic model: grey = no modelled traffic, green free, yellow, orange busy, red jam
          ? ['step', ['coalesce', ['feature-state', 'vc'], -1], '#d1d5db', 0, '#cbd5e1', 0.5, '#facc15', 0.8, '#f97316', 1, '#dc2626', 1.5, '#7f1d1d']
          : '#374151') as never);
      this.map.setPaintProperty('roads', 'line-width', (roads === 'traffic'
        ? ['interpolate', ['linear'], ['coalesce', ['feature-state', 'day'], 0], 0, 0.6, 30000, 5]
        : roads === 'jams'
          ? ['interpolate', ['linear'], ['zoom'],
              8, ['step', ['coalesce', ['feature-state', 'vc'], -1], 0.5, 0.8, 1.5, 1, 2.5],
              13, ['step', ['coalesce', ['feature-state', 'vc'], -1], 1, 0.5, 2, 0.8, 3.5, 1, 5],
              17, ['step', ['coalesce', ['feature-state', 'vc'], -1], 3, 0.5, 5, 0.8, 8, 1, 11]]
        : ['interpolate', ['linear'], ['zoom'], 6, 0.7, 12, ['match', ['get', 'class'], ['residential', 'service', 'track', 'living_street', 'unclassified'], 1.2, 2], 16, ['match', ['get', 'class'], ['residential', 'service', 'track', 'living_street', 'unclassified'], 3, 5], 18, ['match', ['get', 'class'], ['residential', 'service', 'track', 'living_street', 'unclassified'], 6, 9]]) as never);
    });
    // background photo or street map; the colour layers turn see-through over it
    effect(() => {
      const base = this.store.basemap();
      if (!this.ready() || !this.map) return;
      const map = this.map;
      map.setLayoutProperty('satellite', 'visibility', base === 'satellite' ? 'visible' : 'none');
      map.setLayoutProperty('streets', 'visibility', base === 'streets' ? 'visible' : 'none');
      map.setLayoutProperty('land', 'visibility', base === 'none' ? 'visible' : 'none');
      const op = base === 'none' ? 0.55 : 0.3;   // soft colours, so roads and traffic stand out
      map.setPaintProperty('resort-fill', 'fill-opacity', op);
      map.setPaintProperty('district-fill', 'fill-opacity', op);
      map.setPaintProperty('houses', 'circle-color', base === 'satellite' ? 'rgba(255,255,255,0)' : '#ffffff');
      map.setPaintProperty('houses', 'circle-stroke-color', ['case', ['>', ['coalesce', ['get', 'n_car'], 0], 0], base === 'satellite' ? '#60a5fa' : '#2563eb', base === 'satellite' ? '#facc15' : '#6b7280'] as never);
      map.setPaintProperty('houses', 'circle-stroke-width', base === 'satellite' ? 1.2 : 0.8);
    });
    effect(() => {
      const houses = this.store.showHouses() && !this.store.showDots();
      const vehicles = this.store.showVehicles();
      if (!this.ready() || !this.map) return;
      this.map.setLayoutProperty('houses', 'visibility', houses ? 'visible' : 'none');
      for (const id of ['vehicles', 'encounters']) this.map.setLayoutProperty(id, 'visibility', vehicles ? 'visible' : 'none');
      // the volumes follow the run, year, day type and month
      this.store.runId(); this.store.period(); this.store.dayType(); this.store.trafficMonth(); this.store.hasHourly(); this.store.weather();
      if (vehicles) void this.startTraffic(); else this.stopTraffic();
    });
    // re-place road users when the hour, day type or year changes
    effect(() => {
      const t = this.traffic();
      const rows = this.store.hourly.value();
      const hour = this.store.hour();
      if (!t) return;
      const cars = Array.from({ length: 24 }, () => 0), mopeds = Array.from({ length: 24 }, () => 0);
      for (const r of rows) { cars[r.hour] += r.car_trips; mopeds[r.hour] += r.moped_trips; }
      const share = rows.length ? hourShares(cars)[hour] : 1 / 24;
      const mix = { moped: cars[hour] > 0 ? mopeds[hour] / cars[hour] : 0.15, walk: WALK_PER_CAR_TRIP };
      this.view();
      const carDots = this.store.carMode() === 'roads';
      t.place(share, carDots ? 3000 : 2000, hour + 1, mix, this.visibleRoads(t), carDots);
      this.simHours = 0;
    });
    // every home once (static), and every car's tours for the day shown (deck.gl draws them all)
    effect(() => {
      if (!this.ready() || !this.store.gpu() || this.homes()) return;
      this.http.get('/api/geo/households.arrow', { responseType: 'arraybuffer' })
        .subscribe({ next: (b) => this.homes.set(decodeHomes(b)), error: () => undefined });
    });
    // the GPU layers also when the moving traffic is off (the frame loop then does not run)
    effect(() => {
      this.store.view3d(); this.homes(); this.buildings(); this.view();
      if (this.ready() && !this.frame) this.drawGpu(this.store.hour() * 60);
    });
    // 3D: tilt and turn the map; buildings come once when 3D is first switched on
    effect(() => {
      const on = this.store.view3d();
      if (!this.ready() || !this.map) return;
      this.map.easeTo({ pitch: on ? 55 : 0, bearing: on ? -20 : 0, duration: 800 });
      if (on) { this.map.dragRotate.enable(); this.map.touchZoomRotate.enableRotation(); }
      else { this.map.dragRotate.disable(); this.map.touchZoomRotate.disableRotation(); }
      if (on && !this.buildings()) {
        this.http.get('/api/geo/buildings.arrow', { responseType: 'arraybuffer' })
          .subscribe({ next: (b) => this.buildings.set(decodeBuildings(b)), error: () => undefined });
      }
      if (on && !this.store.gpu()) this.store.gpu.set(true);
    });
    effect(() => {
      const on = this.ready() && this.store.gpu() && this.store.showVehicles() && this.store.hasHourly();
      const runId = this.store.runId(), period = this.store.period(), day = this.store.dayType(), bike = this.store.bike();
      const month = this.store.trafficMonth(), weather = this.store.weather();
      this.fleetReq?.unsubscribe();
      if (!on || !runId) { this.fleet.set(null); return; }
      this.fleetReq = this.http.get(`/api/runs/${runId}/fleet`, { params: { period, day_type: day, bike, month, weather }, responseType: 'arraybuffer' })
        .subscribe({ next: (b) => this.fleet.set(decodeFleet(b)), error: () => this.fleet.set(null) });
    });
    effect(() => { if (!this.store.gpu() || !this.store.showVehicles()) this.deck?.setProps({ layers: [] }); });

    // every car of the households in view with its day plan (zoomed in)
    effect(() => {
      const runId = this.store.runId(), period = this.store.period(), day = this.store.dayType(), bike = this.store.bike();
      const weather = this.store.weather();
      this.view();
      const on = this.ready() && this.store.showVehicles() && this.store.carMode() === 'day' && !!this.map && this.map.getZoom() >= DAY_ZOOM;
      if (!on || !runId || !this.map) { this.cars.set(null); return; }
      const b = this.map.getBounds();
      const bbox = viewBox(b.getWest(), b.getSouth(), b.getEast(), b.getNorth(), 0.3);
      // through HttpClient, so a day played round and round over the same view comes from ResponseCache
      this.carsReq?.unsubscribe();
      this.carsReq = this.http.get(`/api/runs/${runId}/cars`, { params: { period, day_type: day, bike, bbox, month: this.store.trafficMonth(), weather, format: 'arrow' }, responseType: 'arraybuffer' })
        .subscribe({ next: (d) => this.cars.set(decodeCars(d)), error: () => this.cars.set(null) });
    });
    // the clicked household: its home and lines to its destinations
    effect(() => {
      const d = this.store.householdDay.hasValue() ? this.store.householdDay.value() : null;
      const sel = this.store.selectedHh();
      if (!this.ready() || !this.map) return;
      const features: GeoJSON.Feature[] = [];
      if (d && sel === d.household.hh_id) {
        const home: [number, number] = [d.household.lon, d.household.lat];
        features.push({ type: 'Feature', properties: { t: 'home' }, geometry: { type: 'Point', coordinates: home } });
        for (const x of Object.values(d.destinations)) {
          features.push({ type: 'Feature', properties: { t: 'link' }, geometry: { type: 'LineString', coordinates: [home, [x.lon, x.lat]] } });
        }
      }
      (this.map.getSource('hh-sel') as GeoJSONSource | undefined)?.setData({ type: 'FeatureCollection', features });
    });
    // trips from homes of car owners for this hour, for the part of the map in view
    effect(() => {
      const mode = this.store.carMode();
      const runId = this.store.runId(), period = this.store.period(), day = this.store.dayType(), hour = this.store.hour();
      this.view();
      const on = this.ready() && this.store.showVehicles() && !this.store.gpu() && (mode === 'homes' || (mode === 'day' && !!this.map && this.map.getZoom() < DAY_ZOOM));
      if (!on || !runId || !this.map) { this.trips.set(null); return; }
      // homes in view plus a margin, so cars also drive in from just outside the screen
      const b = this.map.getBounds();
      const bbox = viewBox(b.getWest(), b.getSouth(), b.getEast(), b.getNorth(), 0.5);
      this.tripsReq?.unsubscribe();
      const params = { period, day_type: day, hour, limit: 400, bbox, bike: this.store.bike(), month: this.store.trafficMonth(), weather: this.store.weather() };
      this.tripsReq = this.http.get<TripsResponse>(`/api/runs/${runId}/trips`, { params })
        .subscribe({ next: (d) => this.trips.set(d), error: () => this.trips.set(null) });
    });
    // rooftop solar: households of the selected run with panels by the selected year
    effect(() => {
      const runId = this.store.runId(), year = Number(periodLabel(this.store.period())), show = this.store.showSolar();
      if (!this.ready() || !this.map) return;
      this.map.setLayoutProperty('solar', 'visibility', show && runId ? 'visible' : 'none');
      if (!runId) return;
      (this.map.getSource('solar') as VectorTileSource | undefined)?.setTiles([`${window.location.origin}/api/tiles/solar/{z}/{x}/{y}.pbf?run=${runId}&year=${year}`]);
    });
    // busy roads and jams this hour (feature state per road), and people at each destination: only what changed
    effect(() => {
      const t = this.store.trafficNow();
      if (!this.ready() || !this.map) return;
      const map = this.map;
      const roads = diffStates(this.roadState, t?.roads ?? []);
      for (const id of roads.remove) map.removeFeatureState({ source: 'roads', sourceLayer: 'roads', id });
      for (const [id, vc, veh, day] of roads.set) map.setFeatureState({ source: 'roads', sourceLayer: 'roads', id }, { vc, veh, day });
      const dests = diffStates(this.destPeople, t?.destinations ?? []);
      for (const id of dests.remove) map.removeFeatureState({ source: 'destinations', id });
      for (const [id, people] of dests.set) map.setFeatureState({ source: 'destinations', id }, { people });
    });
    // cycle paths of the scenario: a green dashed line beside the road
    effect(() => {
      const level = this.store.bike();
      if (!this.ready() || !this.map) return;
      this.map.setLayoutProperty('cycle-paths', 'visibility', level === 'none' ? 'none' : 'visible');
      const classes = level === 'none' ? null : BIKE_CLASSES[level];
      this.map.setFilter('cycle-paths', (classes ? ['in', ['get', 'class'], ['literal', classes]] : null) as never);
    });
    effect(() => {
      const on = this.store.showDestinations();
      const kinds = this.store.destKinds();
      if (!this.ready() || !this.map) return;
      const filter = ['in', DEST_KEY_EXPR, ['literal', kinds]];
      for (const id of ['destinations', 'dest-crowd']) {
        this.map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
        this.map.setFilter(id, filter as never);
      }
    });
    effect(() => {
      const sel = this.store.selectedArea();
      if (this.ready() && this.map) this.map.setFilter('resort-selected', ['==', ['get', 'area_id'], sel]);
    });
  }

  private async init(): Promise<void> {
    let ml: typeof import('maplibre-gl');
    try {
      ml = await import('maplibre-gl');
    } catch {
      this.error.set('The map could not load in this browser.');
      return;
    }
    const origin = window.location.origin;
    // data version in the URLs: after roads or households are reloaded the browser fetches fresh tiles
    const v = await fetch(`${origin}/api/health`).then((r) => r.json()).then((h) => String(h.data_version ?? '0')).catch(() => '0');
    ml.setWorkerUrl(`${origin}/maplibre-gl-worker.mjs`); // copied next to the app by angular.json
    let map: MlMap;
    try {
      map = new ml.Map({
        container: this.box().nativeElement,
        bounds: SURINAME_BOUNDS,
        maxZoom: 20,
        attributionControl: { compact: true, customAttribution: 'Borders: OCHA COD-AB · Roads, buildings, destinations: © OpenStreetMap contributors' },
        style: {
          version: 8,
          sources: {
            resorts: { type: 'geojson', data: `${origin}/api/geo/resorts?v=${v}`, promoteId: 'area_id' },
            districts: { type: 'geojson', data: `${origin}/api/geo/districts?v=${v}` },
            disputed: { type: 'geojson', data: `${origin}/api/geo/disputed` },
            roads: { type: 'vector', tiles: [`${origin}/api/tiles/roads/{z}/{x}/{y}.pbf?v=${v}`], minzoom: 4, maxzoom: 14, promoteId: { roads: 'id' } },
            destinations: { type: 'geojson', data: `${origin}/api/geo/destinations?v=${v}`, promoteId: 'id' },
            satellite: {
              type: 'raster', tileSize: 256, maxzoom: 19,
              tiles: ['https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'],
              attribution: 'Satellite: Esri, Maxar, Earthstar Geographics',
            },
            streets: {
              type: 'raster', tileSize: 256, maxzoom: 19,
              tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],
              attribution: '© OpenStreetMap contributors',
            },
            vehicles: { type: 'geojson', data: { type: 'FeatureCollection', features: [] } },
            'hh-sel': { type: 'geojson', data: { type: 'FeatureCollection', features: [] } },
            households: { type: 'vector', tiles: [`${origin}/api/tiles/households/{z}/{x}/{y}.pbf?v=${v}`], minzoom: 5, maxzoom: 15 },
            // households with rooftop solar in the selected run and year; tiles set when a run is chosen
            solar: { type: 'vector', tiles: [`${origin}/api/tiles/solar/{z}/{x}/{y}.pbf?run=1&year=2026`], minzoom: 5, maxzoom: 15 },
          },
          layers: [
            { id: 'background', type: 'background', paint: { 'background-color': '#dbeafe' } },
            { id: 'land', type: 'fill', source: 'resorts', paint: { 'fill-color': '#f3f4f6' } },
            { id: 'satellite', type: 'raster', source: 'satellite', layout: { visibility: 'none' } },
            { id: 'streets', type: 'raster', source: 'streets', layout: { visibility: 'none' } },
            { id: 'resort-fill', type: 'fill', source: 'resorts', paint: { 'fill-color': '#e5e7eb', 'fill-opacity': 0.85 } },
            { id: 'district-fill', type: 'fill', source: 'districts', layout: { visibility: 'none' }, paint: { 'fill-color': '#e5e7eb', 'fill-opacity': 0.85 } },
            { id: 'disputed-fill', type: 'fill', source: 'disputed', paint: { 'fill-color': '#9ca3af', 'fill-opacity': 0.25 } },
            { id: 'disputed-line', type: 'line', source: 'disputed', paint: { 'line-color': '#6b7280', 'line-dasharray': [2, 2] } },
            { id: 'resort-line', type: 'line', source: 'resorts', paint: { 'line-color': '#ffffff', 'line-width': 0.6 } },
            { id: 'district-line', type: 'line', source: 'districts', paint: { 'line-color': '#374151', 'line-width': 1.2 } },
            { id: 'roads', type: 'line', source: 'roads', 'source-layer': 'roads', paint: { 'line-color': '#374151', 'line-width': 1, 'line-opacity': 0.8 } },
            {
              id: 'households', type: 'circle', source: 'households', 'source-layer': 'households', layout: { visibility: 'none' },
              paint: {
                'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, 1, 12, 2.5, 16, 5],
                'circle-color': ['step', ['get', 'inc_pc'], '#b91c1c', 3000, '#f97316', 6000, '#facc15', 10000, '#4ade80', 20000, '#15803d'],
                'circle-opacity': 0.8,
              },
            },
            {
              id: 'houses', type: 'circle', source: 'households', 'source-layer': 'households', minzoom: 13,
              paint: {
                'circle-radius': ['interpolate', ['linear'], ['zoom'], 13, 1.6, 16, 2.6, 18, 8.4, 20, 33],
                'circle-color': '#ffffff', 'circle-stroke-color': ['case', ['>', ['coalesce', ['get', 'n_car'], 0], 0], '#2563eb', '#6b7280'], 'circle-stroke-width': 0.8,
              },
            },
            {
              id: 'solar', type: 'circle', source: 'solar', 'source-layer': 'solar', layout: { visibility: 'none' },
              paint: {
                'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, 1.2, 12, 2.6, 16, 5, 18, 9],
                'circle-color': '#facc15', 'circle-stroke-color': '#a16207', 'circle-stroke-width': ['interpolate', ['linear'], ['zoom'], 8, 0, 12, 0.8],
                'circle-opacity': 0.95,
              },
            },
            {
              id: 'vehicles', type: 'circle', source: 'vehicles',
              paint: {
                // true size when zoomed in (car ~4.5 m, moped ~2 m, person ~1 m; a house ~10 m), never smaller than a visible dot
                'circle-radius': ['interpolate', ['linear'], ['zoom'],
                  6, ['match', ['get', 'k'], ['car', 'parked'], 1.8, 0.9],
                  16, ['match', ['get', 'k'], ['car', 'parked'], 2.2, 'moped', 1.2, 0.9],
                  18, ['match', ['get', 'k'], ['car', 'parked'], 3.7, 'moped', 1.7, 1.2],
                  20, ['match', ['get', 'k'], ['car', 'parked'], 15, 'moped', 7, 4]],
                'circle-color': ['match', ['get', 'k'], 'car', '#1d4ed8', 'parked', '#475569', 'moped', '#ea580c', '#16a34a'],
                // the clicked household's cars get a yellow ring
                'circle-stroke-color': ['case', ['==', ['get', 's'], 1], '#facc15', '#ffffff'],
                'circle-stroke-width': ['interpolate', ['linear'], ['zoom'],
                  8, ['case', ['==', ['get', 's'], 1], 3, 0],
                  11, ['case', ['==', ['get', 's'], 1], 3, ['match', ['get', 'k'], ['car', 'parked'], 0.6, 0]],
                  15, ['case', ['==', ['get', 's'], 1], 3, 0.5]],
              },
            },
            {
              id: 'encounters', type: 'circle', source: 'vehicles', filter: ['==', ['get', 'c'], 1], minzoom: 13,
              paint: {
                'circle-radius': ['interpolate', ['linear'], ['zoom'], 13, 3, 16, 5, 18, 8, 20, 20],
                'circle-color': 'rgba(0,0,0,0)', 'circle-stroke-color': '#dc2626', 'circle-stroke-width': 1, 'circle-stroke-opacity': 0.8,
              },
            },
            {
              id: 'cycle-paths', type: 'line', source: 'roads', 'source-layer': 'roads', minzoom: 10, layout: { visibility: 'none' },
              paint: {
                'line-color': '#15803d', 'line-dasharray': [1.5, 1],
                'line-width': ['interpolate', ['linear'], ['zoom'], 10, 1, 15, 2, 18, 3],
                'line-offset': ['interpolate', ['linear'], ['zoom'], 10, 2, 15, 5, 18, 10],
              },
            },
            {
              // crowd: a soft disc that grows with the people there this hour
              id: 'dest-crowd', type: 'circle', source: 'destinations', minzoom: 9,
              paint: {
                'circle-radius': ['interpolate', ['linear'], ['zoom'], 9, ['*', 0.35, ['sqrt', ['coalesce', ['feature-state', 'people'], 0]]], 15, ['*', 1.6, ['sqrt', ['coalesce', ['feature-state', 'people'], 0]]]],
                'circle-color': ['match', DEST_KEY_EXPR, ...DEST_KINDS.flatMap((k) => [k.key, k.color]), '#6b7280'] as never,
                'circle-opacity': 0.18, 'circle-stroke-width': 0,
              },
            },
            {
              id: 'destinations', type: 'symbol', source: 'destinations',
              layout: {
                'icon-image': ['concat', 'dest-', DEST_KEY_EXPR] as never,
                'icon-size': ['interpolate', ['linear'], ['zoom'], 6, 0.4, 11, 0.6, 14, 0.85, 17, 1.1],
                'icon-allow-overlap': ['step', ['zoom'], false, 15, true] as never,
                'symbol-sort-key': ['match', DEST_KEY_EXPR, ...DEST_KINDS.flatMap((k) => [k.key, k.rank]), 9] as never,
              },
            },
            { id: 'hh-links', type: 'line', source: 'hh-sel', filter: ['==', ['get', 't'], 'link'], paint: { 'line-color': '#a16207', 'line-width': 2, 'line-dasharray': [2, 1.5] } },
            { id: 'hh-home', type: 'circle', source: 'hh-sel', filter: ['==', ['get', 't'], 'home'], paint: { 'circle-radius': 9, 'circle-color': 'rgba(0,0,0,0)', 'circle-stroke-color': '#facc15', 'circle-stroke-width': 3 } },
            { id: 'resort-selected', type: 'line', source: 'resorts', filter: ['==', ['get', 'area_id'], ''], paint: { 'line-color': '#111827', 'line-width': 2.5 } },
          ],
        },
      });
    } catch (e) {
      this.error.set('The map needs WebGL, which this browser does not offer.');
      return;
    }
    this.map = map;
    (window as unknown as { __map?: MlMap }).__map = map; // for end-to-end tests
    map.addControl(new ml.NavigationControl({ showCompass: false }), 'top-right');
    map.addControl(new ml.ScaleControl({ unit: 'metric' }), 'bottom-left');
    this.popup = new ml.Popup({ closeButton: false, closeOnClick: false, maxWidth: '260px' });
    // icons are drawn when the map first needs one (drawing emoji is slow, and hidden kinds never need theirs)
    map.on('styleimagemissing', (e: { id: string }) => {
      const k = DEST_KIND.get(e.id.replace(/^dest-/, ''));
      const img = k && e.id.startsWith('dest-') ? badge(k) : null;
      if (img && !map.hasImage(e.id)) map.addImage(e.id, img, { pixelRatio: 2 });
    });
    // follow the size of the box (side panels fold open and shut), not only of the window
    this.resize = new ResizeObserver(() => map.resize());
    this.resize.observe(this.box().nativeElement);
    map.on('mousemove', 'destinations', (e) => this.hoverDestination(e));
    map.on('mouseleave', 'destinations', () => { this.popup?.remove(); map.getCanvas().style.cursor = ''; });
    map.on('mousemove', 'roads', (e) => this.hoverRoad(e));
    map.on('mouseenter', 'vehicles', () => { map.getCanvas().style.cursor = 'pointer'; });
    map.on('mouseleave', 'vehicles', () => { map.getCanvas().style.cursor = ''; });
    map.on('mouseleave', 'roads', () => { if (this.store.roads() === 'jams') this.popup?.remove(); });
    map.on('load', () => {
      void this.initDeck(map);
      this.ready.set(true);
      map.flyTo({ center: PARAMARIBO, zoom: 6.4, duration: 0 });
      // the attribution starts folded, as a small (i)
      map.getContainer().querySelector('.maplibregl-ctrl-attrib')?.classList.remove('maplibregl-compact-show');
    });
    map.on('moveend', () => this.view.update((v) => v + 1));
    map.on('mousemove', 'resort-fill', (e) => this.hover(e));
    map.on('mousemove', 'district-fill', (e) => this.hover(e));
    map.on('mouseleave', 'resort-fill', () => this.popup?.remove());
    map.on('mouseleave', 'district-fill', () => this.popup?.remove());
    map.on('click', (e) => {
      // a car or a house: show that household and its day
      const box: [[number, number], [number, number]] = [[e.point.x - 4, e.point.y - 4], [e.point.x + 4, e.point.y + 4]];
      const hit = map.queryRenderedFeatures(box, { layers: ['vehicles', 'houses'].filter((id) => map.getLayoutProperty(id, 'visibility') !== 'none') })
        .find((x) => x.properties?.['h'] !== undefined || x.properties?.['hh_id'] !== undefined);
      if (hit) {
        this.store.selectedHh.set(Number(hit.properties['h'] ?? hit.properties['hh_id']));
        return;
      }
      const f = map.queryRenderedFeatures(e.point, { layers: ['resort-fill', 'land'] })[0];
      this.store.selectedArea.set((f?.properties?.['area_id'] as string) || 'Suriname');
    });
  }

  private hover(e: MapMouseEvent & { features?: { properties: Record<string, unknown> }[] }): void {
    const p = e.features?.[0]?.properties;
    if (!p || !this.map || !this.popup) return;
    // a building or a coloured road under the mouse has its own box
    const over = [this.store.showDestinations() ? 'destinations' : '', this.store.roads() === 'jams' ? 'roads' : ''].filter(Boolean);
    if (over.length && this.map.queryRenderedFeatures(e.point, { layers: over }).some((f) => f.layer.id === 'destinations' || f.state?.['vc'] !== undefined)) return;
    const m = this.store.metric();
    let title: string, value: number | undefined;
    if (m.hourly) {
      title = String(p['district']);
      value = this.districtValues().get(title);
    } else {
      const row = this.store.mapAreas().find((a) => a.area_id === p['area_id']);
      title = `${p['name']} (${p['district']})`;
      value = row ? Number(row[m.key]) : undefined;
    }
    this.map.getCanvas().style.cursor = 'pointer';
    const el = document.createElement('div');
    const b = document.createElement('b');
    b.textContent = title;
    el.append(b, document.createElement('br'), `${m.label}: ${value === undefined ? 'no households' : formatValue(value, m)}`);
    this.popup.setLngLat(e.lngLat).setDOMContent(el).addTo(this.map);
  }

  private hoverDestination(e: MapMouseEvent & { features?: { id?: string | number; properties: Record<string, unknown> }[] }): void {
    const f = e.features?.[0];
    if (!f || !this.map || !this.popup) return;
    const p = f.properties;
    const kind = DEST_KIND.get(destKey(String(p['kind']), p['sub'] as string));
    const [people, arrive] = this.destPeople.get(Number(p['id'])) ?? [0, 0];
    this.map.getCanvas().style.cursor = 'pointer';
    const el = document.createElement('div');
    const b = document.createElement('b');
    b.textContent = `${kind?.icon ?? ''} ${p['name'] || kind?.label || p['kind']}`;
    const lines = [`${kind?.label ?? p['kind']}${p['sub'] && p['sub'] !== p['kind'] ? ` (${String(p['sub']).replace(/_/g, ' ')})` : ''}`];
    if (this.store.trafficNow()) {
      lines.push(`About ${people.toLocaleString('en-US')} people here at ${this.store.hour()}:00`);
      lines.push(`${arrive.toLocaleString('en-US')} cars and mopeds arrive per day`);
    }
    el.append(b);
    for (const l of lines) el.append(document.createElement('br'), l);
    this.popup.setLngLat(e.lngLat).setDOMContent(el).addTo(this.map);
  }

  private hoverRoad(e: MapMouseEvent & { features?: { state?: Record<string, unknown>; properties: Record<string, unknown> }[] }): void {
    if (this.store.roads() !== 'jams' || !this.map || !this.popup) return;
    const f = e.features?.[0];
    const vc = Number(f?.state?.['vc'] ?? NaN), veh = Number(f?.state?.['veh'] ?? 0);
    if (!f || !Number.isFinite(vc)) return;
    const el = document.createElement('div');
    const b = document.createElement('b');
    b.textContent = String(f.properties['name'] || f.properties['class'] || 'Road');
    el.append(b, document.createElement('br'), `${vcLabel(vc)} at ${this.store.hour()}:00: ${veh.toLocaleString('en-US')} vehicles an hour, ${Math.round(vc * 100)}% of capacity`);
    this.popup.setLngLat(e.lngLat).setDOMContent(el).addTo(this.map);
  }

  /** fly to a point (used by the list of jammed roads) */
  flyTo(lon: number, lat: number): void {
    this.map?.flyTo({ center: [lon, lat], zoom: 14 });
  }

  /** zoom to an area (used by the ranking list) */
  zoomTo(areaId: string): void {
    if (!this.map?.getSource('resorts')) return;
    const f = this.map.querySourceFeatures('resorts', { filter: ['==', ['get', 'area_id'], areaId] })[0];
    if (!f) return;
    const flat = ((f.geometry as GeoJSON.Polygon).coordinates as unknown as number[]).flat(Infinity) as number[];
    const xs = flat.filter((_, i) => i % 2 === 0), ys = flat.filter((_, i) => i % 2 === 1);
    this.map.fitBounds([Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)], { padding: 60, maxZoom: 13 });
  }

  /** run, year, day and month the moving-traffic volumes belong to */
  private trafficKey = '';

  private async startTraffic(): Promise<void> {
    // volumes from the household traffic model of the chosen run and time (the same trips as the jams)
    const runId = this.store.runId();
    const q = runId && this.store.hasHourly()
      ? new URLSearchParams({ run_id: String(runId), period: this.store.period(), day_type: this.store.dayType(), month: String(this.store.trafficMonth()), weather: this.store.weather() }).toString()
      : '';
    if ((q !== this.trafficKey || !this.traffic()) && !this.loadingTraffic) {
      this.loadingTraffic = true;
      try {
        // the first traffic model's volumes straight away (static, cached), so road users move at once; the run's own
        // volumes replace them when they are in (the first time for a year they may take a while to compute)
        if (!this.traffic()) this.traffic.set(await this.loadTraffic(`v=${Date.now()}`));
        if (!this.frame) this.frame = requestAnimationFrame((ts) => this.tick(ts));
        if (q) this.traffic.set(await this.loadTraffic(q));
        this.trafficKey = q;
      } catch {
        return;
      } finally {
        this.loadingTraffic = false;
      }
    }
    if (!this.frame) this.frame = requestAnimationFrame((ts) => this.tick(ts));
  }

  private async loadTraffic(query: string): Promise<Traffic> {
    const fc = await (await fetch(`${window.location.origin}/api/geo/traffic?${query}`)).json();
    const roads: TrafficRoad[] = fc.features
      .filter((f: { geometry: { type: string } }) => f.geometry?.type === 'LineString')
      .map((f: { properties: Record<string, unknown>; geometry: { coordinates: [number, number][] } }) => ({
        id: Number(f.properties['id']), cls: String(f.properties['class'] ?? ''), dailyVehicles: Number(f.properties['daily_vehicles']),
        dailyMopeds: f.properties['daily_mopeds'] === undefined ? undefined : Number(f.properties['daily_mopeds']),
        congestion: String(f.properties['congestion'] ?? 'free'), coords: f.geometry.coordinates,
      }));
    return new Traffic(roads);
  }

  private stopTraffic(): void {
    cancelAnimationFrame(this.frame);
    this.frame = 0;
    (this.map?.getSource('vehicles') as GeoJSONSource | undefined)?.setData({ type: 'FeatureCollection', features: [] });
    this.store.trafficStats.set(null);
  }

  /** about 15 frames a second: move every dot, mark cars near slow road users */
  private tick(ts: number): void {
    this.frame = requestAnimationFrame((t) => this.tick(t));
    const t = this.traffic();
    if (!t || !this.map || document.hidden || ts - this.lastTick < 66) return;
    const dt = this.lastTick ? Math.min(ts - this.lastTick, 200) / 1000 : 0;
    this.lastTick = ts;
    this.simHours += dt * SIM_HOURS_PER_SECOND;
    const along = t.along(this.simHours);
    const all = t.positions(this.simHours, along);
    // a calmer map: mopeds and people on foot only from zoom 13; when every car is drawn on the graphics card, the
    // road-flow cars are left out
    const near = this.map.getZoom() >= 13, fleetOn = this.store.gpu() && !!this.fleet() && !!this.homes();
    const keep = all.map((_, i) => (t.vehicles[i].kind === 'car' ? !fleetOn : near));
    const pos = all.filter((_, i) => keep[i]);
    const kinds = t.vehicles.filter((_, i) => keep[i]).map((v) => v.kind);
    const orig = keep.flatMap((k, i) => (k ? [i] : []));
    const features: GeoJSON.Feature<GeoJSON.Point>[] = [];
    let close = 0;
    const plans = this.store.carMode() === 'day' ? this.cars() : null;
    const trips = !plans && this.store.carMode() !== 'roads' ? this.trips() : null;
    const minute = ((this.simHours * 60) % 60 + 60) % 60;
    let day: { driving: number; parked: number; shown: number; total: number } | undefined;
    if (plans) {
      // every car with its own day: driving, parked at its destination, or home (not drawn; the house has a blue ring)
      const now = this.store.hour() * 60 + minute;
      const sel = this.store.selectedHh();
      const driving: [number, number][] = [], drivingHh: number[] = [];
      let parked = 0;
      for (const c of plans.cars) {
        const st = carState(c, now);
        if (st.state === 'home') continue;
        if (st.state === 'parked') {
          parked++;
          features.push({ type: 'Feature', properties: { k: 'parked', c: 0, h: c.hh_id, s: c.hh_id === sel ? 1 : 0 }, geometry: { type: 'Point', coordinates: st.pos } });
        } else { driving.push(st.pos); drivingHh.push(c.hh_id); }
      }
      const hit = new Set(nearOthers(driving, pos, CONFLICT_KM));
      close = hit.size;
      pos.forEach((p, i) => features.push({ type: 'Feature', properties: { k: kinds[i], c: 0 }, geometry: { type: 'Point', coordinates: p } }));
      driving.forEach((p, i) => features.push({ type: 'Feature', properties: { k: 'car', c: hit.has(i) ? 1 : 0, h: drivingHh[i], s: drivingHh[i] === sel ? 1 : 0 }, geometry: { type: 'Point', coordinates: p } }));
      day = { driving: driving.length, parked, shown: plans.shown, total: plans.total };
    } else if (trips) {
      // cars come from homes; mopeds and people are the flow dots
      const cars = trips.trips.map((tr) => tripPosition(tr, minute)).filter((p): p is [number, number] => p !== null);
      const hit = new Set(nearOthers(cars, pos, CONFLICT_KM));
      close = hit.size;
      pos.forEach((p, i) => features.push({ type: 'Feature', properties: { k: kinds[i], c: 0 }, geometry: { type: 'Point', coordinates: p } }));
      cars.forEach((p, i) => features.push({ type: 'Feature', properties: { k: 'car', c: hit.has(i) ? 1 : 0 }, geometry: { type: 'Point', coordinates: p } }));
    } else {
      const hit = new Set(t.conflicts(along));
      close = hit.size;
      pos.forEach((p, i) => features.push({ type: 'Feature', properties: { k: kinds[i], c: hit.has(orig[i]) ? 1 : 0 }, geometry: { type: 'Point', coordinates: p } }));
    }
    (this.map.getSource('vehicles') as GeoJSONSource | undefined)?.setData({ type: 'FeatureCollection', features });
    const fleetNow = this.drawGpu(this.store.hour() * 60 + minute);
    if (ts - this.lastStats < STATS_MS && this.store.trafficStats()) return;
    this.lastStats = ts;
    this.store.trafficStats.set({
      perDot: t.perDot, cars: Math.round(t.onRoad.car), mopeds: Math.round(t.onRoad.moped), walkers: Math.round(t.onRoad.walk),
      passings: Math.round(t.passingsPerHour), close, speedFree: t.carSpeedFree, speedMixed: t.carSpeedMixed,
      tripsHour: trips?.total_trips, tripPerDot: trips?.per_dot, tripCars: trips ? features.filter((f) => f.properties?.['k'] === 'car').length : undefined,
      day, fleet: fleetNow ? { driving: fleetNow.driving, parked: fleetNow.parked, home: fleetNow.home } : undefined,
    });
  }

  /** deck.gl over the map (its own canvas on top), loaded only when the map is up */
  private async initDeck(map: MlMap): Promise<void> {
    try {
      const [{ MapboxOverlay }, { ScatterplotLayer, ColumnLayer }, { HexagonLayer }] = await Promise.all(
        [import('@deck.gl/mapbox'), import('@deck.gl/layers'), import('@deck.gl/aggregation-layers')]);
      const overlay = new MapboxOverlay({ interleaved: false, layers: [] });
      map.addControl(overlay as never);
      this.deck = overlay;
      this.deckLayers = { Scatterplot: ScatterplotLayer as never, Column: ColumnLayer as never, Hexagon: HexagonLayer as never };
    } catch {
      this.store.gpu.set(false);   // no WebGL2: the map's own sampled layers
    }
  }

  /** 3D: hexagon columns of households (zoomed out) and raised buildings (zoomed in) */
  private layers3d(zoom: number): unknown[] {
    const L = this.deckLayers!, homes = this.homes(), b = this.buildings(), out: unknown[] = [];
    if (homes && zoom < 14) {
      const idx = this.hexIdx ??= Array.from({ length: homes.n }, (_, i) => i);
      out.push(new L.Hexagon({
        id: 'hex-households', data: idx, extruded: true, radius: zoom < 9 ? 1500 : zoom < 11 ? 600 : 250, elevationScale: zoom < 9 ? 12 : 4,
        getPosition: (i: number) => [homes.lon[i], homes.lat[i]],
        getColorWeight: (i: number) => homes.inc?.[i] ?? 0, colorAggregation: 'MEAN',
        colorScaleType: 'quantize', colorDomain: [0, 25000],
        colorRange: [incomeColor(1000), incomeColor(4000), incomeColor(8000), incomeColor(15000), incomeColor(30000)].map((c) => c.slice(0, 3)),
        opacity: zoom < 11 ? 0.85 : 0.5, coverage: 0.9, pickable: false,
        updateTriggers: { getPosition: homes.n },
      }));
    }
    if (b && zoom >= 11) {
      const cls = this.buildingCls ??= buildingClasses(b);
      cls.forEach((c, k) => out.push(new L.Column({
        id: `buildings-${k}`, data: { length: c.n, attributes: { getPosition: { value: c.pos, size: 2 }, getElevation: { value: c.elev, size: 1 }, getFillColor: { value: c.color, size: 4, normalized: true } } },
        diskResolution: 4, angle: 45, radius: c.radius, extruded: true, elevationScale: 1, material: { ambient: 0.5, diffuse: 0.6, shininess: 8 },
      })));
    }
    return out;
  }
  private hexIdx?: number[];

  /** homes (until houses take over at zoom 13) and every car, at this minute of the day */
  private drawGpu(minuteOfDay: number): FleetState | null {
    const homes = this.homes(), fleet = this.fleet(), L = this.deckLayers;
    if (!this.deck || !L || !this.map || !this.store.gpu()) return null;
    const zoom = this.map.getZoom();
    const layers: unknown[] = [];
    if (homes && zoom < 13 && this.store.showHouses() && this.store.showDots()) {
      if (this.homesPos?.length !== homes.n * 2) {
        this.homesPos = new Float32Array(homes.n * 2);
        for (let i = 0; i < homes.n; i++) { this.homesPos[2 * i] = homes.lon[i]; this.homesPos[2 * i + 1] = homes.lat[i]; }
      }
      const pos = this.homesPos;
      layers.push(new L.Scatterplot({
        id: 'gpu-homes', data: { length: homes.n, attributes: { getPosition: { value: pos, size: 2 } } },
        getFillColor: [148, 163, 184, 140], radiusUnits: 'meters', getRadius: 6, radiusMinPixels: 0.6, radiusMaxPixels: 3,
        updateTriggers: { getPosition: homes.n },
      }));
    }
    if (this.store.view3d()) layers.unshift(...this.layers3d(zoom));
    let st: FleetState | null = null;
    // zoomed in with every car on its real route (day plans), deck.gl leaves the cars to that layer
    const detailed = this.store.carMode() === 'day' && zoom >= DAY_ZOOM && this.cars();
    if (homes && fleet && this.store.showVehicles() && !detailed) {
      st = this.fleetState = fleetAt(fleet, homes, minuteOfDay, this.fleetState);
      layers.push(new L.Scatterplot({
        id: 'gpu-cars', data: { length: fleet.cars, attributes: { getPosition: { value: st.positions, size: 2 }, getFillColor: { value: st.colors, size: 4, normalized: true } } },
        radiusUnits: 'meters', getRadius: 5, radiusMinPixels: 0.9, radiusMaxPixels: 6,
        updateTriggers: { getPosition: minuteOfDay, getFillColor: minuteOfDay },
      }));
    }
    this.deck.setProps({ layers });
    return st;
  }

  ngOnDestroy(): void {
    cancelAnimationFrame(this.frame);
    this.resize?.disconnect();
    this.map?.remove();
  }
}

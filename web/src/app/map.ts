import { ChangeDetectionStrategy, Component, ElementRef, OnDestroy, afterNextRender, computed, effect, inject, signal, viewChild } from '@angular/core';
import type { Map as MlMap, MapMouseEvent, Popup } from 'maplibre-gl';
import { Store } from './store';
import { colorScale, formatValue, hourlyValue, matchExpression, resortColours } from './metrics';

const SURINAME_BOUNDS: [number, number, number, number] = [-58.1, 1.8, -53.9, 6.05];
const PARAMARIBO: [number, number] = [-55.2, 5.83];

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

  /** colour per resort for an area metric */
  private readonly resortFill = computed(() => resortColours(this.store.areas.value(), this.store.metric()));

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
      const scale = colorScale([...dv.values()], m);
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
        ? ['interpolate', ['linear'], ['coalesce', ['get', 'daily_vehicles'], 0], 0, '#fde68a', 5000, '#f59e0b', 15000, '#dc2626', 30000, '#7f1d1d']
        : '#374151') as never);
      this.map.setPaintProperty('roads', 'line-width', (roads === 'traffic'
        ? ['interpolate', ['linear'], ['coalesce', ['get', 'daily_vehicles'], 0], 0, 0.6, 30000, 5]
        : ['interpolate', ['linear'], ['zoom'], 6, 0.7, 12, 2]) as never);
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
    ml.setWorkerUrl(`${origin}/maplibre-gl-worker.mjs`); // copied next to the app by angular.json
    let map: MlMap;
    try {
      map = new ml.Map({
        container: this.box().nativeElement,
        bounds: SURINAME_BOUNDS,
        maxZoom: 17,
        attributionControl: { compact: true, customAttribution: 'Borders: OCHA COD-AB · Roads, buildings: © OpenStreetMap contributors' },
        style: {
          version: 8,
          sources: {
            resorts: { type: 'geojson', data: `${origin}/api/geo/resorts`, promoteId: 'area_id' },
            districts: { type: 'geojson', data: `${origin}/api/geo/districts` },
            disputed: { type: 'geojson', data: `${origin}/api/geo/disputed` },
            roads: { type: 'vector', tiles: [`${origin}/api/tiles/roads/{z}/{x}/{y}.pbf`], minzoom: 4, maxzoom: 14 },
            households: { type: 'vector', tiles: [`${origin}/api/tiles/households/{z}/{x}/{y}.pbf`], minzoom: 5, maxzoom: 14 },
          },
          layers: [
            { id: 'background', type: 'background', paint: { 'background-color': '#dbeafe' } },
            { id: 'land', type: 'fill', source: 'resorts', paint: { 'fill-color': '#f3f4f6' } },
            { id: 'resort-fill', type: 'fill', source: 'resorts', paint: { 'fill-color': '#e5e7eb', 'fill-opacity': 0.85 } },
            { id: 'district-fill', type: 'fill', source: 'districts', layout: { visibility: 'none' }, paint: { 'fill-color': '#e5e7eb', 'fill-opacity': 0.85 } },
            { id: 'disputed-fill', type: 'fill', source: 'disputed', paint: { 'fill-color': '#9ca3af', 'fill-opacity': 0.25 } },
            { id: 'disputed-line', type: 'line', source: 'disputed', paint: { 'line-color': '#6b7280', 'line-dasharray': [2, 2] } },
            { id: 'resort-line', type: 'line', source: 'resorts', paint: { 'line-color': '#ffffff', 'line-width': 0.6 } },
            { id: 'district-line', type: 'line', source: 'districts', paint: { 'line-color': '#374151', 'line-width': 1.2 } },
            { id: 'roads', type: 'line', source: 'roads', 'source-layer': 'roads', paint: { 'line-color': '#374151', 'line-width': 1, 'line-opacity': 0.7 } },
            {
              id: 'households', type: 'circle', source: 'households', 'source-layer': 'households', layout: { visibility: 'none' },
              paint: {
                'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, 1, 12, 2.5, 16, 5],
                'circle-color': ['step', ['get', 'inc_pc'], '#b91c1c', 3000, '#f97316', 6000, '#facc15', 10000, '#4ade80', 20000, '#15803d'],
                'circle-opacity': 0.8,
              },
            },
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
    map.on('load', () => {
      this.ready.set(true);
      map.flyTo({ center: PARAMARIBO, zoom: 6.4, duration: 0 });
    });
    map.on('mousemove', 'resort-fill', (e) => this.hover(e));
    map.on('mousemove', 'district-fill', (e) => this.hover(e));
    map.on('mouseleave', 'resort-fill', () => this.popup?.remove());
    map.on('mouseleave', 'district-fill', () => this.popup?.remove());
    map.on('click', (e) => {
      const f = map.queryRenderedFeatures(e.point, { layers: ['resort-fill', 'land'] })[0];
      this.store.selectedArea.set((f?.properties?.['area_id'] as string) || 'Suriname');
    });
  }

  private hover(e: MapMouseEvent & { features?: { properties: Record<string, unknown> }[] }): void {
    const p = e.features?.[0]?.properties;
    if (!p || !this.map || !this.popup) return;
    const m = this.store.metric();
    let title: string, value: number | undefined;
    if (m.hourly) {
      title = String(p['district']);
      value = this.districtValues().get(title);
    } else {
      const row = this.store.areas.value().find((a) => a.area_id === p['area_id']);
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

  /** zoom to an area (used by the ranking list) */
  zoomTo(areaId: string): void {
    if (!this.map?.getSource('resorts')) return;
    const f = this.map.querySourceFeatures('resorts', { filter: ['==', ['get', 'area_id'], areaId] })[0];
    if (!f) return;
    const flat = ((f.geometry as GeoJSON.Polygon).coordinates as unknown as number[]).flat(Infinity) as number[];
    const xs = flat.filter((_, i) => i % 2 === 0), ys = flat.filter((_, i) => i % 2 === 1);
    this.map.fitBounds([Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)], { padding: 60, maxZoom: 13 });
  }

  ngOnDestroy(): void { this.map?.remove(); }
}

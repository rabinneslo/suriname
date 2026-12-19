import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { DecimalPipe } from '@angular/common';
import { Store } from './store';
import { colorClasses, formatValue, periodLabel } from './metrics';
import { persisted } from './ui/prefs';

/**
 * The key on the map: what the colours mean, then one line per layer that is on. Its own component, so the moving
 * traffic numbers (refreshed twice a second) only redraw this box. The notes fold away to free the map.
 */
@Component({
  selector: 'app-map-legend',
  imports: [DecimalPipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './map-legend.html',
  styleUrl: './map-legend.css',
})
export class MapLegend {
  protected readonly store = inject(Store);
  protected readonly periodLabel = periodLabel;
  protected readonly expanded = persisted('legend.open', false);

  /** colour classes of the map */
  protected readonly scaleKey = computed(() => {
    const m = this.store.metric();
    return colorClasses(this.store.colorDomain(), m).map((c) => ({ color: c.color, label: formatValue(c.from, m) }));
  });
  protected readonly solarRun = computed(() => (this.store.national.value().at(-1)?.solar_households ?? 0) > 5000);
}

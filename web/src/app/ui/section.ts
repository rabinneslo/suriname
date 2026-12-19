import { ChangeDetectionStrategy, Component, OnInit, WritableSignal, inject, input, Injector, runInInjectionContext, signal } from '@angular/core';
import { persisted } from './prefs';

/** A group of controls in the side panel that folds open and shut; it remembers its state. */
@Component({
  selector: 'app-section',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<details class="sec" [open]="open()" (toggle)="toggled($event)" [attr.data-testid]="'sec-' + key()">
    <summary><span class="t">{{ title() }}</span><ng-content select="[badge]" /></summary>
    <div class="body"><ng-content /></div>
  </details>`,
  styles: `
    .sec { border-bottom: 1px solid #e5e7eb; }
    summary { list-style: none; cursor: pointer; display: flex; align-items: center; gap: 6px; padding: 9px 2px 7px;
      font-size: 11px; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; color: #374151; user-select: none; }
    summary::-webkit-details-marker { display: none; }
    summary::before { content: '▸'; font-size: 10px; color: #9ca3af; transition: transform 0.15s; }
    .sec[open] > summary::before { transform: rotate(90deg); }
    summary:hover .t { color: #111827; }
    .body { display: flex; flex-direction: column; gap: 8px; padding: 0 2px 12px; }
  `,
})
export class Section implements OnInit {
  readonly key = input.required<string>();
  readonly title = input.required<string>();
  /** open the first time the app is used */
  readonly startOpen = input(true);
  private readonly injector = inject(Injector);
  protected open: WritableSignal<boolean> = signal(true);

  ngOnInit(): void {
    this.open = runInInjectionContext(this.injector, () => persisted(`sec.${this.key()}`, this.startOpen()));
  }

  protected toggled(e: Event): void {
    const now = (e.target as HTMLDetailsElement).open;
    if (now !== this.open()) this.open.set(now);
  }
}

import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { App } from './app';
import { MapView } from './map';
import { Component } from '@angular/core';

@Component({ selector: 'app-map', template: '' })
class FakeMap { zoomTo(): void {} }

describe('App', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({ imports: [App], providers: [provideHttpClient(), provideHttpClientTesting()] })
      .overrideComponent(App, { remove: { imports: [MapView] }, add: { imports: [FakeMap] } })
      .compileComponents();
  });

  it('renders the controls and fills the panel from the API', async () => {
    const f = TestBed.createComponent(App);
    const http = TestBed.inject(HttpTestingController);
    const settle = async () => { for (let i = 0; i < 3; i++) { f.detectChanges(); await new Promise((r) => setTimeout(r)); } };
    await settle();
    http.expectOne('/api/scenarios').flush([{ id: 2, scenario: 'oil_balanced', status: 'done', progress: 1 }]);
    http.expectOne('/api/runs').flush([{ id: 2, scenario: 'oil_balanced', status: 'running', progress: 0.5, years: '2027-2035', hours: 'off' }]);
    await settle();
    http.expectOne('/api/runs/2/periods').flush(['Baseline', '2027']);
    await settle();
    http.expectOne((r) => r.url === '/api/runs/2/areas' && r.params.get('period') === 'Baseline').flush([
      { level: 'national', area_id: 'Suriname', households: 171715, persons: 627176, median_inc_pp: 6000, poverty_pct: 17.1, unemployment_pct: 8, kwh_month: 400 },
    ]);
    http.match(() => true).forEach((r) => r.flush([]));
    await settle();
    const el: HTMLElement = f.nativeElement;
    expect(el.querySelector('[data-testid=area-title]')?.textContent).toBe('Suriname');
    expect(el.querySelector('[data-testid=area-value]')?.textContent).toContain('6,000');
    expect(el.querySelector('[data-testid=year]')?.textContent).toBe('2026');
    expect(el.querySelector('[data-testid=run-list] li .status')?.textContent).toBe('50%');
  });
});

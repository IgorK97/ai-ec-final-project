import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import { renderMarkdown } from './markdown';
import { TicketPayload } from './models';

export interface PackageFiles {
  note: string;
  ticket: string;
  trace: string;
}

@Component({
  selector: 'app-package-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="pkg">
      <header>
        <h3>Пакет результата <code>outbox/{{ folder() || runId() }}/</code></h3>
        <div class="dl">
          @for (f of fileNames; track f) {
            <a class="btn ghost sm" [href]="'/api/runs/' + runId() + '/files/' + f + '?download=true'">⬇ {{ f }}</a>
          }
        </div>
      </header>
      <nav class="tabs" role="tablist">
        <button role="tab" [class.on]="tab() === 'note'" (click)="tab.set('note')">Сменный лист</button>
        <button role="tab" [class.on]="tab() === 'ticket'" (click)="tab.set('ticket')">Заявка / отказ</button>
        <button role="tab" [class.on]="tab() === 'trace'" (click)="tab.set('trace')">Трасса</button>
      </nav>
      <div class="pane">
        @switch (tab()) {
          @case ('note') {
            <article class="md" [innerHTML]="noteHtml()"></article>
          }
          @case ('ticket') {
            @if (ticket(); as t) {
              @if (t.created) {
                <div class="ticket ok">
                  <div class="tid">✅ {{ t.ticket_id }}</div>
                  <dl>
                    <dt>Оборудование</dt><dd>{{ t.equipment_id }}</dd>
                    <dt>Приоритет</dt><dd>{{ t.priority }}</dd>
                    <dt>Проблема</dt><dd>{{ t.problem }}</dd>
                    <dt>Основание</dt><dd>{{ t.reason }}</dd>
                    <dt>Создана</dt><dd>{{ t.created_at }}</dd>
                  </dl>
                </div>
              } @else {
                <div class="ticket no">
                  <div class="tid">🚫 Заявка не создана</div>
                  <p>{{ t.refusal?.reason }}</p>
                </div>
              }
            }
          }
          @case ('trace') {
            <pre class="trace">{{ files()?.trace }}</pre>
          }
        }
      </div>
    </section>
  `,
  styles: [`
    .pkg { border: 1px solid var(--line); border-radius: 16px; background: var(--surface); overflow: hidden; }
    header { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 14px 16px 0; flex-wrap: wrap; }
    h3 { margin: 0; font-size: 16px; }
    code { font-family: ui-monospace, Menlo, monospace; font-size: 12px; color: var(--muted); }
    .dl { display: flex; gap: 6px; flex-wrap: wrap; }
    .tabs { display: flex; gap: 4px; padding: 10px 12px 0; border-bottom: 1px solid var(--line); }
    .tabs button { background: none; border: 0; padding: 8px 12px; border-radius: 8px 8px 0 0; color: var(--muted); font: inherit; font-size: 14px; cursor: pointer; border-bottom: 2px solid transparent; }
    .tabs button.on { color: var(--accent); border-bottom-color: var(--accent); font-weight: 600; }
    .pane { padding: 16px; }
    .md :is(h2, h3, h4) { margin: 18px 0 8px; font-size: 16px; }
    .md h2:first-child { margin-top: 0; font-size: 18px; }
    .md p, .md li { line-height: 1.55; font-size: 14px; }
    .md blockquote { margin: 10px 0; padding: 8px 12px; border-left: 3px solid var(--warn); background: var(--warn-soft); border-radius: 0 8px 8px 0; }
    .md code { background: var(--surface-2); padding: 1px 5px; border-radius: 4px; color: var(--text); }
    .md .tbl { overflow-x: auto; }
    .md table { border-collapse: collapse; width: 100%; font-size: 13px; }
    .md th, .md td { border: 1px solid var(--line); padding: 6px 8px; text-align: left; vertical-align: top; }
    .md th { background: var(--surface-2); }
    .ticket { border-radius: 12px; padding: 14px 16px; }
    .ticket.ok { background: var(--ok-soft); }
    .ticket.no { background: var(--surface-2); }
    .tid { font-weight: 700; font-size: 16px; margin-bottom: 8px; }
    dl { display: grid; grid-template-columns: 120px 1fr; gap: 6px 14px; margin: 0; font-size: 14px; }
    dt { color: var(--muted); } dd { margin: 0; overflow-wrap: anywhere; }
    .trace { max-height: 460px; overflow: auto; font-size: 12px; background: var(--surface-2); padding: 12px; border-radius: 10px; margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
  `],
})
export class PackageViewComponent {
  runId = input.required<string>();
  folder = input<string>('');
  files = input<PackageFiles | null>(null);
  tab = signal<'note' | 'ticket' | 'trace'>('note');
  fileNames = ['shift_note.md', 'ticket.json', 'trace.json'];

  noteHtml = computed(() => renderMarkdown(this.files()?.note ?? ''));
  ticket = computed<TicketPayload | null>(() => {
    try {
      return JSON.parse(this.files()?.ticket ?? 'null') as TicketPayload | null;
    } catch {
      return null;
    }
  });
}

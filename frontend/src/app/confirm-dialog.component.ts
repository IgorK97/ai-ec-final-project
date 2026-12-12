import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { Pending } from './models';

@Component({
  selector: 'app-confirm-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="backdrop" role="dialog" aria-modal="true" aria-labelledby="cd-title">
      <div class="modal">
        <h3 id="cd-title">Подтвердите запись в учёт</h3>
        <p class="sub">Заявка будет создана только после вашего подтверждения.</p>
        <dl>
          <dt>Оборудование</dt><dd>{{ str(pending().args['equipment_id']) }}</dd>
          <dt>Приоритет</dt><dd>{{ str(pending().args['priority']) }}</dd>
          <dt>Проблема</dt><dd>{{ str(pending().args['problem']) }}</dd>
          <dt>Основание</dt><dd>{{ str(pending().args['reason']) }}</dd>
          @if (pending().why) { <dt>Зачем шаг</dt><dd>{{ pending().why }}</dd> }
        </dl>
        <div class="actions">
          <button class="btn ghost" (click)="decide.emit(false)">Отклонить</button>
          <button class="btn primary" (click)="decide.emit(true)">Создать заявку</button>
        </div>
      </div>
    </div>
  `,
  styles: [`
    .backdrop { position: fixed; inset: 0; background: rgba(8, 12, 20, .55); backdrop-filter: blur(3px); display: grid; place-items: center; z-index: 50; padding: 16px; }
    .modal { background: var(--surface); border: 1px solid var(--line); border-radius: 16px; padding: 22px; width: min(560px, 100%); box-shadow: 0 24px 60px rgba(0,0,0,.35); }
    h3 { margin: 0 0 4px; font-size: 18px; }
    .sub { margin: 0 0 14px; color: var(--muted); font-size: 14px; }
    dl { display: grid; grid-template-columns: 120px 1fr; gap: 8px 14px; margin: 0 0 18px; font-size: 14px; }
    dt { color: var(--muted); }
    dd { margin: 0; overflow-wrap: anywhere; }
    .actions { display: flex; justify-content: flex-end; gap: 10px; }
  `],
})
export class ConfirmDialogComponent {
  pending = input.required<Pending>();
  decide = output<boolean>();
  str(v: unknown): string {
    return v === undefined || v === null ? '—' : String(v);
  }
}

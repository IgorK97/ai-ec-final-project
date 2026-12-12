import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { JsonPipe, KeyValuePipe } from '@angular/common';
import { Ev, StepGroup, ToolResult } from './models';

const TOOL_LABEL: Record<string, string> = {
  search_docs: 'Поиск по документам (RAG)',
  get_equipment_status: 'Статус оборудования',
  lookup_equipment: 'Проверка кода в реестре',
  create_ticket: 'Создание заявки',
};

@Component({
  selector: 'app-timeline',
  imports: [JsonPipe, KeyValuePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <ol class="tl">
      @for (g of groups(); track g.step) {
        <li class="stepbox">
          <div class="stepno" [class.last]="g.step === maxSteps()">{{ g.step }}</div>
          <div class="stepbody">
            @for (e of g.items; track e.i) {
              @switch (e.kind) {
                @case ('thought') {
                  <p class="thought">💭 {{ e.text }}</p>
                }
                @case ('tool_call') {
                  <div class="card call">
                    <div class="row"><span class="tag tool">{{ label(e.name) }}</span><code>{{ e.name }}</code></div>
                    @if (e.why) { <p class="why">Зачем: {{ e.why }}</p> }
                    <div class="args">
                      @for (a of e.args | keyvalue; track a.key) {
                        <span class="chip"><b>{{ a.key }}</b> {{ a.value }}</span>
                      }
                    </div>
                  </div>
                }
                @case ('observation') {
                  <div class="card obs" [class.bad]="isBad(e.result)">
                    <div class="row"><span class="tag">Результат</span><code>{{ e.name }}</code></div>
                    @if (e.result; as r) {
                      @if (r.error) {
                        <p class="err">{{ r.error }}</p>
                      }
                      @if (r.status) {
                        <p>
                          <b>{{ r.equipment_id }}</b>: <span class="badge st">{{ r.status }}</span>
                          <span class="muted"> · {{ r.location }} · последнее ТО {{ r.last_service }}</span>
                        </p>
                      }
                      @if (r.conflict_with_docs) {
                        <p class="conflict">⚠️ {{ r.conflict_with_docs }}</p>
                      }
                      @if (r.ticket_id) {
                        <p>✅ Создана заявка <b>{{ r.ticket_id }}</b> на {{ r.equipment_id }}</p>
                      }
                      @if (r.found) { <p>✔ В реестре: <b>{{ r.equipment_id }}</b> — {{ r.name }}</p> }
                      @if (r.sources && r.sources.length) {
                        <div class="srcs">
                          @for (s of r.sources; track s.doc_id + s.section) {
                            <details>
                              <summary><span class="badge doc">{{ s.doc_id }}</span> {{ s.section }} <span class="muted">· {{ s.score }}</span></summary>
                              <pre>{{ s.excerpt }}</pre>
                            </details>
                          }
                        </div>
                      } @else if (e.name === 'search_docs' && !r.error) {
                        <p class="muted">Ничего релевантного не найдено — система не выдумывает ответ.</p>
                      }
                      <details class="raw"><summary>JSON</summary><pre>{{ r | json }}</pre></details>
                    }
                  </div>
                }
                @case ('guard') {
                  <div class="card guard"><span class="tag warn">{{ e.info ? 'Политика хоста' : 'Заблокировано хостом' }}</span> {{ e.error }}</div>
                }
                @case ('invalid_action') {
                  <div class="card guard bad"><span class="tag bad">Недопустимое действие</span> {{ e.name }} — {{ e.error }}
                    <span class="muted"> (шаг потрачен, модель получила ошибку)</span></div>
                }
                @case ('confirm_request') {
                  <div class="card hitl"><span class="tag warn">Нужно подтверждение человека</span> заявка на запись ждёт решения</div>
                }
                @case ('confirm') {
                  <div class="card" [class.okc]="e.approved" [class.bad]="!e.approved">
                    {{ e.approved ? '✔ Человек подтвердил запись' : '✘ Человек отклонил запись' }}
                  </div>
                }
              }
            }
          </div>
        </li>
      }
    </ol>
  `,
  styles: [`
    .tl { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 14px; }
    .stepbox { display: grid; grid-template-columns: 34px 1fr; gap: 12px; }
    .stepno { width: 30px; height: 30px; border-radius: 50%; background: var(--accent-soft); color: var(--accent); font-weight: 700;
      display: grid; place-items: center; font-size: 13px; }
    .stepno.last { background: var(--warn-soft); color: var(--warn); }
    .stepbody { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
    .card { border: 1px solid var(--line); border-radius: 12px; padding: 10px 12px; background: var(--surface); font-size: 14px; }
    .card.call { border-left: 3px solid var(--accent); }
    .card.obs { border-left: 3px solid var(--ok); }
    .card.obs.bad, .card.bad { border-left: 3px solid var(--bad); }
    .card.guard { border-left: 3px solid var(--warn); }
    .card.hitl { border-left: 3px solid var(--warn); background: var(--warn-soft); }
    .card.okc { border-left: 3px solid var(--ok); }
    .row { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; flex-wrap: wrap; }
    code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: var(--muted); }
    .tag { font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; padding: 2px 8px; border-radius: 99px;
      background: var(--surface-2); color: var(--muted); }
    .tag.tool { background: var(--accent-soft); color: var(--accent); }
    .tag.warn { background: var(--warn-soft); color: var(--warn); }
    .tag.bad { background: var(--bad-soft); color: var(--bad); }
    .why { margin: 2px 0 6px; color: var(--muted); font-size: 13px; }
    .args { display: flex; gap: 6px; flex-wrap: wrap; }
    .chip { background: var(--surface-2); border-radius: 8px; padding: 2px 8px; font-size: 12px; max-width: 100%; overflow-wrap: anywhere; }
    .chip b { color: var(--muted); font-weight: 600; margin-right: 4px; }
    .thought { margin: 0; color: var(--muted); font-style: italic; font-size: 13px; }
    .err { color: var(--bad); margin: 2px 0; }
    .conflict { background: var(--warn-soft); color: var(--warn); border-radius: 8px; padding: 6px 10px; margin: 6px 0; }
    .badge { border-radius: 6px; padding: 1px 8px; font-size: 12px; font-weight: 600; }
    .badge.st { background: var(--ok-soft); color: var(--ok); }
    .badge.doc { background: var(--accent-soft); color: var(--accent); }
    .muted { color: var(--muted); }
    .srcs details, .raw { margin-top: 4px; }
    summary { cursor: pointer; font-size: 13px; }
    pre { white-space: pre-wrap; overflow-wrap: anywhere; background: var(--surface-2); border-radius: 8px; padding: 8px 10px; font-size: 12px; margin: 6px 0 0; }
    p { margin: 2px 0; }
  `],
})
export class TimelineComponent {
  groups = input.required<StepGroup[]>();
  maxSteps = input<number>(12);

  label(name?: string): string {
    return (name && TOOL_LABEL[name]) || name || 'инструмент';
  }
  isBad(r?: ToolResult): boolean {
    return !!r && (r.ok === false || !!r.error);
  }
}

export function groupBySteps(events: Ev[]): StepGroup[] {
  const groups: StepGroup[] = [];
  for (const e of events) {
    if (e.kind === 'step') {
      groups.push({ step: e.step ?? groups.length + 1, items: [] });
    } else if (['thought', 'tool_call', 'observation', 'guard', 'invalid_action', 'confirm_request', 'confirm'].includes(e.kind)) {
      if (!groups.length) groups.push({ step: 1, items: [] });
      groups[groups.length - 1].items.push(e);
    }
  }
  return groups;
}

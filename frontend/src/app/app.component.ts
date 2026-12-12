import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { Subscription, forkJoin } from 'rxjs';
import { ApiService, StreamMsg } from './api.service';
import { ConfirmDialogComponent } from './confirm-dialog.component';
import { Example, Ev, Health, HistoryItem, RunView, Stats } from './models';
import { PackageFiles, PackageViewComponent } from './package-view.component';
import { TimelineComponent, groupBySteps } from './timeline.component';

const KIND_TITLE: Record<string, string> = {
  штатная: 'Штатные',
  отказная: 'Отказы и безопасность',
  справка: 'Справка (RAG)',
  лимит: 'Лимит шагов',
};

const STATUS_TITLE: Record<string, string> = {
  running: 'Выполняется',
  awaiting_confirm: 'Ждёт подтверждения',
  done: 'Готово',
  error: 'Ошибка',
};

const emptyStats = (max: number): Stats => ({ steps: 0, max_steps: max, tools: [], confirmations: 0, tokens: 0, stop: '' });

@Component({
  selector: 'app-root',
  imports: [TimelineComponent, ConfirmDialogComponent, PackageViewComponent],
  templateUrl: './app.component.html',
  styleUrl: './app.component.css',
})
export class AppComponent implements OnInit {
  private api = inject(ApiService);
  private sub?: Subscription;

  health = signal<Health | null>(null);
  examples = signal<Example[]>([]);
  history = signal<HistoryItem[]>([]);
  task = signal('');
  run = signal<RunView | null>(null);
  files = signal<PackageFiles | null>(null);
  error = signal('');
  theme = signal<'light' | 'dark'>('light');

  busy = computed(() => {
    const s = this.run()?.status;
    return s === 'running' || s === 'awaiting_confirm';
  });
  maxSteps = computed(() => this.run()?.stats.max_steps || this.health()?.max_steps || 12);
  groups = computed(() => groupBySteps(this.run()?.events ?? []));
  currentStep = computed(() => this.run()?.stats.steps ?? 0);
  progress = computed(() => Math.min(100, Math.round((this.currentStep() / this.maxSteps()) * 100)));
  conflicts = computed(() =>
    (this.run()?.events ?? [])
      .filter((e) => e.kind === 'observation' && e.result?.conflict_with_docs)
      .map((e) => e.result?.conflict_with_docs as string),
  );
  exampleGroups = computed(() => {
    const map = new Map<string, Example[]>();
    for (const ex of this.examples()) {
      const key = KIND_TITLE[ex.kind] ?? ex.kind;
      map.set(key, [...(map.get(key) ?? []), ex]);
    }
    return [...map.entries()].map(([title, items]) => ({ title, items }));
  });
  situationLabel = computed(() => {
    const s = this.run()?.situation;
    if (!s) return '';
    const map: Record<string, string> = {
      known: `Код в реестре: ${s.known_codes.join(', ')}`,
      // control: `Просьба пуск/останов — управление запрещено (${s.known_codes.join(', ')})`,
      // unknown_code: `Кода нет в реестре: ${s.unknown_codes.join(', ')}`,
      no_code: 'Код оборудования не назван',
      // offtopic: 'Вопрос вне задач смены',
    };
    return map[s.kind] ?? s.kind;
  });

  statusTitle(s?: string): string {
    return (s && STATUS_TITLE[s]) || '';
  }

  ngOnInit(): void {
    const saved = this.readTheme();
    this.setTheme(saved ?? (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'));
    this.api.health().subscribe({ next: (h) => this.health.set(h), error: () => this.health.set(null) });
    this.api.examples().subscribe({ next: (r) => this.examples.set(r.examples) });
    this.refreshHistory();
  }

  // ---- тема
  private readTheme(): 'light' | 'dark' | null {
    try {
      const v = localStorage.getItem('theme');
      return v === 'dark' || v === 'light' ? v : null;
    } catch {
      return null;
    }
  }
  private setTheme(t: 'light' | 'dark'): void {
    this.theme.set(t);
    document.documentElement.setAttribute('data-theme', t);
    try {
      localStorage.setItem('theme', t);
    } catch {
      /* приватный режим — не критично */
    }
  }
  toggleTheme(): void {
    this.setTheme(this.theme() === 'dark' ? 'light' : 'dark');
  }

  // ---- ввод
  pick(ex: Example): void {
    if (this.busy()) return;
    this.task.set(ex.task);
  }
  onInput(ev: Event): void {
    this.task.set((ev.target as HTMLTextAreaElement).value);
  }
  onKey(ev: KeyboardEvent): void {
    if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) {
      ev.preventDefault();
      this.submit();
    }
  }

  // ---- прогон
  submit(): void {
    const text = this.task().trim();
    if (text.length < 3 || this.busy()) return;
    this.error.set('');
    this.files.set(null);
    this.api.start(text).subscribe({
      next: (r) => this.attach(r.id, text),
      error: (e) => this.error.set(this.message(e)),
    });
  }

  private attach(id: string, task: string): void {
    this.run.set({
      id, task, status: 'running', events: [], answer: null, stats: emptyStats(this.health()?.max_steps ?? 12),
      pending: null, ticket: null, refused: null, situation: null,
    });
    this.sub?.unsubscribe();
    this.sub = this.api.stream(id).subscribe({
      next: (m) => this.onMessage(m),
      error: (e) => this.error.set(this.message(e)),
    });
    this.refreshHistory();
  }

  private onMessage(m: StreamMsg): void {
    if (m.type === 'end') {
      this.finish();
      return;
    }
    const e: Ev = m.event;
    this.run.update((r) => {
      if (!r) return r;
      const next: RunView = { ...r, events: [...r.events, e], stats: { ...r.stats } };
      switch (e.kind) {
        case 'step':
          next.stats.steps = e.step ?? next.stats.steps;
          next.stats.max_steps = e.max_steps ?? next.stats.max_steps;
          break;
        case 'confirm_request':
          next.status = 'awaiting_confirm';
          next.pending = { name: e.name ?? 'create_ticket', args: e.args ?? {}, why: e.why, step: e.step };
          break;
        case 'confirm':
          next.status = 'running';
          next.pending = null;
          break;
        case 'final':
          next.answer = e.text ?? null;
          break;
        case 'error':
          next.error = e.text ?? 'Ошибка';
          break;
      }
      return next;
    });
  }

  /** Конец потока: забираем итоговый снимок (заявка/отказ, статистика) и файлы пакета. */
  private finish(): void {
    const r = this.run();
    if (!r) return;
    this.api.getRun(r.id).subscribe({
      next: (snap) => {
        this.run.set(snap);
        this.loadFiles(snap.id);
        this.refreshHistory();
      },
      error: (e) => this.error.set(this.message(e)),
    });
  }

  private loadFiles(id: string): void {
    forkJoin({
      note: this.api.file(id, 'shift_note.md'),
      ticket: this.api.file(id, 'ticket.json'),
      trace: this.api.file(id, 'trace.json'),
    }).subscribe({ next: (f) => this.files.set(f), error: () => this.files.set(null) });
  }

  decide(approved: boolean): void {
    const r = this.run();
    if (!r) return;
    this.api.confirm(r.id, approved).subscribe({ error: (e) => this.error.set(this.message(e)) });
  }

  // ---- история
  refreshHistory(): void {
    this.api.history().subscribe({ next: (h) => this.history.set(h.runs), error: () => undefined });
  }

  open(item: HistoryItem): void {
    if (this.busy()) return;
    this.sub?.unsubscribe();
    this.error.set('');
    this.task.set(item.task);
    this.api.getRun(item.id).subscribe({
      next: (snap) => {
        this.run.set(snap);
        if (snap.status === 'running' || snap.status === 'awaiting_confirm') {
          this.files.set(null);
          this.run.set({ ...snap, events: [] });
          this.sub = this.api.stream(item.id).subscribe({ next: (m) => this.onMessage(m) });
        } else {
          this.loadFiles(item.id);
        }
      },
      error: () => this.openFromDisk(item),
    });
  }

  /** Сервис перезапускался — прогона нет в памяти, но пакет лежит на диске. */
  private openFromDisk(item: HistoryItem): void {
    forkJoin({
      note: this.api.file(item.id, 'shift_note.md'),
      ticket: this.api.file(item.id, 'ticket.json'),
      trace: this.api.file(item.id, 'trace.json'),
    }).subscribe({
      next: (f) => {
        const trace = JSON.parse(f.trace) as { folder?: string; task: string; events: Ev[]; stats: Stats; answer: string | null; situation: RunView['situation'] };
        const ticket = JSON.parse(f.ticket) as { created: boolean; refusal?: { reason: string } } & Record<string, unknown>;
        this.run.set({
          id: item.id, folder: trace.folder ?? item.folder, task: trace.task, status: 'done', events: trace.events, answer: trace.answer, stats: trace.stats, pending: null,
          ticket: ticket.created ? ticket : null, refused: ticket.created ? null : (ticket.refusal ?? null), situation: trace.situation,
        });
        this.files.set(f);
      },
      error: (e) => this.error.set(this.message(e)),
    });
  }

  private message(e: unknown): string {
    const err = e as { error?: { detail?: string }; message?: string };
    return err?.error?.detail || err?.message || 'Неизвестная ошибка';
  }
}

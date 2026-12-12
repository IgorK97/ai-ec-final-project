import { HttpClient } from '@angular/common/http';
import { Injectable, NgZone, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Example, Ev, Health, HistoryItem, RunView } from './models';

export type StreamMsg = { type: 'event'; event: Ev } | { type: 'end'; status: string };

@Injectable({ providedIn: 'root' })
export class ApiService {
  private http = inject(HttpClient);
  private zone = inject(NgZone);

  health(): Observable<Health> {
    return this.http.get<Health>('/api/health');
  }
  examples(): Observable<{ examples: Example[] }> {
    return this.http.get<{ examples: Example[] }>('/api/examples');
  }
  history(): Observable<{ runs: HistoryItem[] }> {
    return this.http.get<{ runs: HistoryItem[] }>('/api/runs');
  }
  start(task: string): Observable<{ id: string; status: string }> {
    return this.http.post<{ id: string; status: string }>('/api/runs', { task });
  }
  confirm(id: string, approved: boolean): Observable<unknown> {
    return this.http.post(`/api/runs/${id}/confirm`, { approved });
  }
  getRun(id: string): Observable<RunView> {
    return this.http.get<RunView>(`/api/runs/${id}`);
  }
  file(id: string, name: string): Observable<string> {
    return this.http.get(`/api/runs/${id}/files/${name}`, { responseType: 'text' });
  }
  fileUrl(id: string, name: string): string {
    return `/api/runs/${id}/files/${name}?download=true`;
  }

  /** События цикла по SSE. EventSource сам переподключается и шлёт Last-Event-ID — дублей не будет. */
  stream(id: string): Observable<StreamMsg> {
    return new Observable<StreamMsg>((sub) => {
      const es = new EventSource(`/api/runs/${id}/stream`);
      es.onmessage = (m) => this.zone.run(() => sub.next({ type: 'event', event: JSON.parse(m.data) as Ev }));
      es.addEventListener('end', (m) => {
        const data = JSON.parse((m as MessageEvent).data) as { status: string };
        this.zone.run(() => {
          sub.next({ type: 'end', status: data.status });
          sub.complete();
        });
        es.close();
      });
      es.onerror = () => {
        if (es.readyState === EventSource.CLOSED) {
          this.zone.run(() => sub.error(new Error('Соединение с сервером потеряно')));
        }
      };
      return () => es.close();
    });
  }
}

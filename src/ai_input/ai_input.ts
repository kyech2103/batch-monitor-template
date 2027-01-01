// AI 입력: 메신저 공정 보고 → batch-assist 함수 → 미리보기 체크리스트 → 기존 저장 경로(batchSync.save).
// 기존 코드는 이 기능을 모른다: 버튼·창·스타일을 이 폴더가 직접 붙이고, index.html의 한 줄이 이 파일을 불러온다.
// 이 파일은 배치 목록을 직접 만들지 않는다: 저장할 목록은 core.ts의 apply만 만든다 (배치 삭제 불가).
import { sanitizeInput as esc, type Batch } from '../batch/core';
import { ZONES } from '../batch/zone';
import { pushAudit } from '../main/audit';
import { batchSync, zoneInfo } from '../main/batches';
import { handleApplySchedule, openScheduleConfirmSheet } from '../mobile/TodoTab';
import { sb } from '../sb';
import { SUPABASE_KEY, SUPABASE_URL } from '../supabase';
import { apply, plan, type Change, type Line, type Plan, type PlanContext } from './core';
import './ai_input.css';

interface Reply { ok: boolean; reason?: string; changes?: unknown; notes?: unknown; logId?: unknown }

let changes: Change[] = [];         // 마지막 해석 결과: 충돌 때 다시 계산하는 재료
let notes = '';
let logId: number | null = null;    // 서버 해석 기록 id: [오류 보고]로 표시할 때 쓴다
let preview: Plan | null = null;    // 지금 화면에 보이는 미리보기
let busy = false;                   // 해석·적용 중 잠금 (두 번 눌러도 한 번만)

const SAVE_FAILED = '저장 실패: 인터넷 연결을 확인해 주세요';
const REASON_TEXT: Record<string, string> = {
  auth: '다시 로그인해 주세요',
  rate: '잠시 뒤에 다시 해 주세요',
  too_long: '보고는 2000자까지 넣을 수 있어요',
  bad_request: '보낼 수 없는 내용이에요. 다시 확인해 주세요',
  model: 'AI가 답하지 못했어요. 다시 변환해 주세요',
  network: '인터넷 연결을 확인해 주세요',
  disabled: 'AI 기능이 꺼져 있어요',
  too_many_lots: '한 번에 배치 4개까지만 바꿀 수 있어요. 나눠서 넣어 주세요'
};

const $ = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;
const modal = () => $<HTMLDialogElement>('batch-assist-modal');
const input = () => $<HTMLTextAreaElement>('batch-assist-text');
const context = (batches: Batch[]): PlanContext => ({ batches, zones: ZONES, now: new Date(), zoneOf: b => zoneInfo(b).zoneId });

/** 열기. 인증 안 된 작업자면 인증 창을 먼저 띄운다 (PC에는 수정 전 작업자 확인이 따로 없으므로). */
function open() {
  if (!window.currentWorker?.id) return window.openOperatorModal(true);
  changes = [];
  clearPreview();
  showStatus('');
  refreshApply();
  modal().showModal();
  input().focus();
}

/** 함수 호출. 키는 서버에만 있고 화면은 Google을 직접 부르지 않는다. */
async function request(text: string): Promise<Reply> {
  try {
    const token = (await sb.auth.getSession()).data.session?.access_token || '';
    const res = await fetch(`${SUPABASE_URL}/functions/v1/batch-assist`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', apikey: SUPABASE_KEY, Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(90000),
      body: JSON.stringify({
        text,
        lots: batchSync.read().map(b => b && b.lotNumber).filter(Boolean).slice(0, 50),
        zones: Object.entries(ZONES).map(([id, z]) => [id, (z.name || id).slice(0, 30)]).slice(0, 40)
      })
    });
    const body = await res.json().catch(() => null);
    return body && typeof body === 'object' ? body : { ok: false, reason: 'model' };
  } catch {
    return { ok: false, reason: 'network' };
  }
}

async function runParse() {
  const text = input().value.trim();
  if (busy || !text) return;
  logId = null;
  clearPreview();
  setBusy(true);
  showStatus('변환하는 중이에요…');
  try {
    const res = await request(text);
    if (!res.ok) return showStatus(REASON_TEXT[res.reason || ''] || REASON_TEXT.rate);
    changes = Array.isArray(res.changes) ? res.changes : [];
    notes = typeof res.notes === 'string' ? res.notes : '';
    logId = Number.isInteger(res.logId) ? res.logId as number : null;
    preview = plan(changes, context(batchSync.read()));
    showStatus('');
    renderPreview(preview, '');
  } finally {
    setBusy(false);
  }
}

function lineHtml(l: Line, checked: Map<string | undefined, boolean>) {
  const on = checked.get(l.id) ?? l.on;
  const note = l.error || l.warn;
  return `<label class="ba-line${l.error ? ' is-error' : ''}">
      <input type="checkbox" class="ba-check" data-id="${esc(l.id)}"${on && !l.error ? ' checked' : ''}${l.error ? ' disabled' : ''}>
      <span class="ba-line-main">
        <span class="ba-label">${esc(l.label)}</span>
        <span class="ba-change">${esc(l.before)} → <b>${esc(l.after)}</b></span>
        ${l.quotes.length ? `<small class="ba-quote">${esc(l.quotes.join(' / '))}</small>` : ''}
        ${note ? `<small class="ba-warn">${esc(note)}</small>` : ''}
      </span>
    </label>`;
}

/**
 * 미리보기: 로트를 크게, 그 아래 줄마다 체크박스 + '라벨: 전 → 후' + 근거 원문 + 경고.
 * 모델이 만든 글(quote·memo·notes)은 esc를 거쳐서만 넣는다. 다시 계산해도 사용자가 끈 줄은 꺼진 채로 둔다.
 */
function renderPreview(p: Plan, notice: string) {
  const box = $('batch-assist-preview');
  const checked = new Map([...box.querySelectorAll<HTMLInputElement>('.ba-check')].map(c => [c.dataset.id, c.checked]));
  const groups = p.groups.map(g => `<section class="ba-group">
      <h3 class="ba-lot">${esc(g.lot)}</h3>
      ${g.lines.map(l => lineHtml(l, checked)).join('')}
    </section>`).join('');
  const rest = p.skipped.map(s => `<li>${esc(s.why)}${s.quote ? ` <small class="ba-quote">${esc(s.quote)}</small>` : ''}</li>`);
  if (notes) rest.push(`<li>${esc(notes)}</li>`);
  box.innerHTML = (notice ? `<p class="ba-notice">${esc(notice)}</p>` : '')
    + (groups || '<p class="ba-empty">적용할 변경을 찾지 못했어요</p>')
    + (rest.length ? `<section class="ba-skipped"><h4>적용하지 않는 내용</h4><ul>${rest.join('')}</ul></section>` : '')
    + (logId ? '<button type="button" class="pt-btn pt-btn--secondary ba-flag" id="btn-assist-flag">오류 보고</button>' : '');
  refreshApply();
}

function clearPreview() {
  preview = null;
  $('batch-assist-preview').innerHTML = '';
}

/** 체크된 Line.id */
const checkedIds = () => new Set([...document.querySelectorAll<HTMLInputElement>('#batch-assist-preview .ba-check:checked')].map(c => c.dataset.id!));

function refreshApply() {
  $<HTMLButtonElement>('btn-assist-apply').disabled = busy || !preview || checkedIds().size === 0;
}

function setBusy(on: boolean) {
  busy = on;
  $<HTMLButtonElement>('btn-assist-parse').disabled = on;
  refreshApply();
}

/**
 * 적용: 서버 최신 목록 다시 읽기 → core.ts apply → 저장 → 화면 반영·감사 기록.
 * 충돌이면 최신 목록으로 다시 계산해 보여 주고 저장하지 않는다 (사용자가 확인하고 다시 적용).
 */
async function runApply() {
  if (busy || !preview) return;
  setBusy(true);
  try {
    const { data: latest, error } = await batchSync.fetchLatest();
    if (error || !latest) return showStatus(SAVE_FAILED);
    const checked = checkedIds();
    const timesChanged = preview.groups.some(g => g.lines.some(l => checked.has(l.id) && (l.op === 'start' || l.op === 'end')));
    const out = apply(latest, preview, checked, new Date());
    if (!out.ok && out.reason === 'conflict') {
      batchSync.apply(latest);
      preview = plan(changes, context(latest));
      showStatus('');
      return renderPreview(preview, '다른 곳에서 먼저 수정해서 최신 내용으로 다시 계산했어요. 확인하고 다시 적용해 주세요');
    }
    if (!out.ok) return showStatus(out.message);
    if (!(await batchSync.save(out.list)).success) return showStatus(SAVE_FAILED);
    out.audit.forEach(pushAudit);
    clearPreview();
    input().value = '';
    showStatus(`${out.audit.length}개 배치에 적용했어요`, true);
    if (timesChanged) offerTodoSchedule();
  } finally {
    setBusy(false);
  }
}

/** 공정 시각을 바꿨으면 모바일 배치 수정과 같은 [일정 반영] 버튼·확인 시트를 띄운다. */
function offerTodoSchedule() {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'm-btn m-btn-primary';
  btn.textContent = '일정 반영';
  btn.addEventListener('click', () => {
    modal().close(); // 모달 dialog가 최상위 층이라 닫아야 body에 붙는 확인 시트가 보인다
    openScheduleConfirmSheet(() => handleApplySchedule(btn, window.MobileBridge!));
  });
  $('batch-assist-status').append(' 공정 시각이 바뀌었어요. 할 일·알림에 반영하려면 ', btn);
}

/** 잘못 읽은 결과를 기록에 표시해 두면, 나중에 그 보고를 모아 규칙을 고친다 (supabase/schema.sql의 assist_log). */
async function flagLog(btn: HTMLButtonElement) {
  btn.disabled = true;
  const { data, error } = await sb.rpc('flag_assist_log', { p_id: logId });
  btn.textContent = !error && data ? '알려 주셔서 고마워요. 기록했어요' : '기록하지 못했어요';
}

function showStatus(msg: string, ok = false) {
  const el = $('batch-assist-status');
  el.textContent = msg;
  el.classList.toggle('is-ok', ok);
}

const DIALOG_HTML = `<dialog id="batch-assist-modal" class="pt-dialog pt-dialog--m shelf-modal" aria-labelledby="batch-assist-title">
    <header class="pt-head">
      <div class="pt-head__title-group">
        <h2 id="batch-assist-title" class="pt-head__title">AI 입력</h2>
        <span class="pt-head__sub">공정 보고를 배치에 반영해요. 적용 전에 미리보기로 확인합니다</span>
      </div>
      <button type="button" class="pt-icon-btn btn-dialog-close" id="btn-assist-close" aria-label="닫기">×</button>
    </header>
    <div class="pt-body ba-body">
      <textarea id="batch-assist-text" rows="6" maxlength="2000" aria-label="공정 보고" placeholder="공정 보고 메시지를 그대로 붙여 넣으세요&#10;직접 쓸 땐: 로트 + 공정 + 할 일 (+ 날짜·시각)&#10;예) PA260101 공정4 완료 11/10 14:30&#10;예) PA260102 샘플 5개 빼"></textarea>
      <button type="button" class="pt-btn pt-btn--secondary ba-parse" id="btn-assist-parse">변환</button>
      <div id="batch-assist-status" class="ba-status" role="status" aria-live="polite"></div>
      <div id="batch-assist-preview" class="ba-preview"></div>
    </div>
    <footer class="pt-foot">
      <button type="button" class="pt-btn pt-btn--secondary" id="btn-assist-cancel">닫기</button>
      <button type="button" class="pt-btn pt-btn--primary" id="btn-assist-apply" disabled>적용</button>
    </footer>
  </dialog>`;

function makeButton(id: string, className: string, html: string, title = '') {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.id = id;
  btn.className = className;
  if (title) btn.title = title;
  btn.innerHTML = html;
  btn.addEventListener('click', open);
  return btn;
}

/** 모바일 배치 목록은 다시 그려질 수 있으므로, 검색창 옆에 버튼이 없을 때만 다시 붙인다. */
function ensureMobileButton() {
  const search = $('m-batch-search');
  if (!search || search.nextElementSibling?.id === 'm-btn-ai-input') return;
  search.after(makeButton('m-btn-ai-input', 'm-btn', 'AI 입력'));
}

document.body.insertAdjacentHTML('beforeend', DIALOG_HTML);
$('btn-batch-modal-trigger')?.after(makeButton('btn-batch-assist', 'header-btn', '<span>AI 입력</span>', '메신저 공정 보고를 붙여 넣어 배치에 반영'));
const mobileRoot = $('m-app');
if (mobileRoot) new MutationObserver(ensureMobileButton).observe(mobileRoot, { childList: true, subtree: true });
ensureMobileButton();
$('btn-assist-parse').addEventListener('click', runParse);
$('btn-assist-apply').addEventListener('click', runApply);
$('btn-assist-close').addEventListener('click', () => modal().close());
$('btn-assist-cancel').addEventListener('click', () => modal().close());
$('batch-assist-preview').addEventListener('change', refreshApply);
$('batch-assist-preview').addEventListener('click', e => { const t = e.target as HTMLButtonElement; if (t.id === 'btn-assist-flag') flagLog(t); });

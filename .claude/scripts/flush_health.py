"""Flush health deadline derived from bounded runner retries, never score tuning."""
import time
import math

CLAUDE_TIMEOUT = 240
ANTIGRAVITY_TIMEOUT = 270
MAINTENANCE_TIMEOUT = 15
# Two schema attempts; each may run Antigravity, then fall back to two Claude
# model-selection attempts.
FLUSH_BUDGET = 2 * (2 * CLAUDE_TIMEOUT + ANTIGRAVITY_TIMEOUT) + MAINTENANCE_TIMEOUT


def classify(state: dict, now: float | None = None) -> tuple[str, str]:
    status = state.get('status')
    detail = f"{state.get('detail', 'durum kaydı')}; epoch {state.get('ts', 'yok')}"
    if not isinstance(status, str):
        return '🟡', 'bilinmeyen durum; ' + detail
    if status == 'ok':
        return '🟢', 'başarılı; ' + detail
    if status in {'fail', 'failed'}:
        return '🔴', 'başarısız; ' + detail
    if status == 'timeout':
        return '🔴', 'timeout; ' + detail
    if status == 'inflight':
        ts = state.get('ts')
        if type(ts) not in (int, float) or not math.isfinite(ts) or ts > (time.time() if now is None else now):
            return '🟡', 'bilinmeyen çalışma zamanı; ' + detail
        if (time.time() if now is None else now) - ts > FLUSH_BUDGET:
            return '🔴', f'timeout; bütçe {FLUSH_BUDGET}s; ' + detail
        return '🟡', f'çalışıyor; bütçe {FLUSH_BUDGET}s; ' + detail
    return '🟡', 'bilinmeyen durum; ' + detail

#!/usr/bin/env python3
"""İkinci Beyin / Echo - Unified Second Brain Management CLI.

Provides lightweight, deterministic operations for İkinci Beyin second-brain:
  - doctor:  Health check for vault, companion, git, and state storage.
  - clean:   Garbage collector for orphaned locks and stale flush dumps.
  - search:  Fast FTS5 search across notes, companion, and knowledge base.
  - status:  Displays active threads, handoff card, and open actions.
  - receipt: Lightweight semantic outcome logger without heavy background compile.
  - queue:   Manage retired queue records (unretire).
"""

from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
from typing import Any

VAULT_ROOT = Path(__file__).resolve().parent
SCRIPTS_DIR = VAULT_ROOT / ".claude" / "scripts"
STATE_DIR = SCRIPTS_DIR / ".state"
COMPANION_DIR = VAULT_ROOT / "🔮 850-Companion"
DAILY_DIR = VAULT_ROOT / "daily"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
import _portalock

DEFAULT_LOCK_MAX_AGE_SECONDS = 3600  # 1 saat
_STATE_CLEANUP_RULES: tuple[tuple[str, int], ...] = (
    ("flush-*.json", 3 * 24 * 60 * 60),
    ("session_start_time.*", 7 * 24 * 60 * 60),
    ("session_start_head.*", 7 * 24 * 60 * 60),
    ("prompt_count.*", 7 * 24 * 60 * 60),
    ("antigravity-*.json", 7 * 24 * 60 * 60),
)


def _busy_vault_processes(root: Path) -> list[int]:
    """Kasa betiklerini calistiran diger surecleri (pid) dondur.

    Kilit dosyasi silmek, dosyayi acmis ama henuz flock almamis bir surec
    varken karsilikli dislamayi bozar (eski inode'u kilitler, yeni gelen yeni
    inode'u kilitler). Bu yuzden kasa geneli supurme yalniz kasa bostayken yapilir.
    """
    marker = str(root / ".claude")
    own = os.getpid()
    busy: list[int] = []
    proc = Path("/proc")
    if not proc.is_dir():
        return busy
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name) == own:
            continue
        try:
            cmdline = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        if marker in cmdline:
            busy.append(int(entry.name))
    return busy


def run_clean(
    dry_run: bool = False,
    older_than_seconds: float = DEFAULT_LOCK_MAX_AGE_SECONDS,
    vault_root: Path | None = None,
    state_dir: Path | None = None,
    all_locks: bool = False,
) -> dict[str, Any]:
    """Sahipsiz kilitleri ve .state altindaki eski dosyalari temizle.

    Varsayilan: yalniz .state kokundeki kilitler; ``all_locks`` ile kasa geneli.
    Her iki durumda da kasa betikleri calisiyorsa kilitlere dokunulmaz
    (dry-run haric).
    """
    root = vault_root if vault_root is not None else VAULT_ROOT
    if state_dir is not None:
        state = state_dir
    elif vault_root is not None:
        state = vault_root / ".claude" / "scripts" / ".state"
    else:
        state = STATE_DIR

    # Kilit dosyasi silmek yalniz kasa bostayken guvenli: kilidi alan taraf
    # yol/inode dogrulamasi yapmadigi icin acik-ama-kilitsiz bir surec varken
    # silme karsilikli dislamayi bozar.
    skipped_busy = [] if dry_run else _busy_vault_processes(root)
    swept_locks: list[Path] = []
    if skipped_busy:
        print(f"[clean] Kasa betikleri calisiyor (pid: {', '.join(map(str, skipped_busy[:5]))}); kilitler atlandi.")
    elif all_locks:
        swept_locks = _portalock.sweep_stale_locks(
            root,
            older_than_seconds=older_than_seconds,
            dry_run=dry_run,
        )
    else:
        cutoff = time.time() - older_than_seconds
        if state.is_dir():
            for p in sorted(state.glob("*.lock")):
                try:
                    st = p.lstat()
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode) and st.st_size == 0 and st.st_mtime <= cutoff \
                        and _portalock._try_sweep_lock(p, cutoff, dry_run):
                    swept_locks.append(p)

    deleted_jsons = 0
    deleted_state_files = 0
    freed_bytes = 0
    if state.is_dir():
        now = time.time()
        for entry in sorted(state.iterdir(), key=lambda p: p.name):
            name = entry.name
            # .lock dosyalari yalnizca flock destekli sweep_stale_locks ile yonetilir
            if name.endswith(".lock"):
                continue
            max_age = next(
                (age for pattern, age in _STATE_CLEANUP_RULES if fnmatch.fnmatchcase(name, pattern)),
                None,
            )
            if max_age is None:
                continue
            try:
                st = entry.lstat()
                if not stat.S_ISREG(st.st_mode):
                    continue
                if st.st_mtime < now - max_age:
                    freed_bytes += st.st_size
                    if not dry_run:
                        entry.unlink()
                    if fnmatch.fnmatchcase(name, "flush-*.json"):
                        deleted_jsons += 1
                    else:
                        deleted_state_files += 1
            except OSError:
                pass

    action_label = "Would delete" if dry_run else "Deleted"
    print(
        f"[clean] {action_label}: {len(swept_locks)} orphaned locks, "
        f"{deleted_jsons} stale flush dumps, {deleted_state_files} stale state files."
    )
    print(f"[clean] Freed space: {freed_bytes / 1024:.1f} KB")
    return {
        "locks": swept_locks,
        "flush_dumps": deleted_jsons,
        "state_files": deleted_state_files,
        "freed_bytes": freed_bytes,
        "dry_run": dry_run,
    }


def run_makbuz(n: int, plan: bool = False) -> None:
    """Son oturum makbuzlarını kısa göster."""
    import receipt
    makbuzlar = receipt.son(STATE_DIR, max(1, n))
    if not makbuzlar:
        print("[makbuz] Henüz makbuz yok.")
        return
    for m in makbuzlar:
        print(f"{m['baslangic'][:16].replace('T', ' ')}–{m['bitis'][11:16]}  oturum {m['anahtar'][:8]}")
        for c in m.get("commitler", [])[:10]:
            print(f"  commit {c['hash']} {c['mesaj'][:70]}")
        dosyalar = m.get("dosyalar", [])
        for f in dosyalar[:15]:
            print(f"  ~ {f}")
        if len(dosyalar) > 15:
            print(f"  … +{len(dosyalar) - 15} dosya")
        if plan:
            print("  geri alma (otomatik uygulanmaz):")
            for satir in m.get("geri_alma_plani", []):
                print(f"    {satir}")
        print()


def run_doctor() -> None:
    """Perform health and integrity diagnostics."""
    print("=" * 60)
    print(" İkinci Beyin / Echo Ikinci Beyin Durumu")
    print("=" * 60)

    # 1. Companion Core files
    companion_ok = True
    core_files = ["Core.md", "Kurallar.md", "Last-Session.md", "Threads.md"]
    print("\n[1] Companion Katmani:")
    for f in core_files:
        p = COMPANION_DIR / f
        if p.is_file():
            size = p.stat().st_size
            print(f"  [OK]   {f:<18} ({size} byte)")
        else:
            print(f"  [HATA] {f:<18} [EKSIK]")
            companion_ok = False

    # 2. State & Storage
    print("\n[2] State ve Depolama Durumu:")
    if STATE_DIR.is_dir():
        all_files = list(STATE_DIR.glob("*"))
        total_size = sum(f.stat().st_size for f in all_files if f.is_file())
        lock_count = sum(1 for f in all_files if f.suffix == ".lock")
        json_count = sum(1 for f in all_files if f.suffix == ".json")
        sqlite_count = sum(1 for f in all_files if f.suffix == ".sqlite")

        print(f"  - Toplam dosya: {len(all_files)}")
        print(f"  - Boyut:        {total_size / 1024 / 1024:.2f} MB")
        print(f"  - Kilitler (.lock): {lock_count}" + (" [UYARI: Temizlik onerilir (echo.py clean)]" if lock_count > 10 else " [OK]"))
        print(f"  - JSON dokumleri:  {json_count}")
        print(f"  - SQLite DB:      {sqlite_count} adet")
    else:
        print("  - State dizini bulunamadi.")

    # 3. Git Status
    print("\n[3] Git Durumu:")
    try:
        res = subprocess.run(
            ["git", "status", "--short"],
            cwd=VAULT_ROOT,
            capture_output=True,
            text=True,
            timeout=5,
        )
        lines = [l for l in res.stdout.splitlines() if l.strip()]
        if not lines:
            print("  [OK] Calisma dizini temiz (uncommitted degisiklik yok).")
        else:
            print(f"  [BILGI] {len(lines)} adet islenmemis/izlenmeyen degisiklik mevcut.")
            for l in lines[:5]:
                print(f"     {l}")
            if len(lines) > 5:
                print(f"     ... ve {len(lines) - 5} dosya daha")
    except Exception as e:
        print(f"  [HATA] Git kontrolu basarisiz: {e}")

    # 4. FTS5 Search Database
    print("\n[4] Arama Motoru (FTS5):")
    search_script = SCRIPTS_DIR / "memory_search.py"
    if search_script.is_file():
        print("  [OK] memory_search.py mevcut.")
    else:
        print("  [HATA] memory_search.py eksik.")

    print("\n" + "=" * 60)


def run_search(query: str, limit: int | None = None, note_type: str | None = None,
               since: str | None = None, path_glob: str | None = None,
               include_archive: bool = False, as_json: bool = False) -> None:
    """Execute SQLite FTS5 search.

    Filtreler dogrudan `memory_search.py`ye gecer; CLI iki yuzeyi ayri
    tutmaz, ayni sozlesme her ikisinde de gecerlidir.
    """
    search_script = SCRIPTS_DIR / "memory_search.py"
    if not search_script.is_file():
        print("[error] memory_search.py bulunamadı.")
        sys.exit(1)
    argv = [sys.executable, str(search_script), query]
    if limit is not None:
        argv += ["--limit", str(limit)]
    if note_type:
        argv += ["--type", note_type]
    if since:
        argv += ["--since", since]
    if path_glob:
        argv += ["--path", path_glob]
    if include_archive:
        argv.append("--include-archive")
    if as_json:
        argv.append("--json")
    subprocess.run(argv, cwd=VAULT_ROOT)


def run_status() -> None:
    """Show current session handoff and active threads."""
    print("=" * 60)
    print(" İkinci Beyin Aktif Durum Ozeti")
    print("=" * 60)

    handoff = COMPANION_DIR / "Session-Handoff.md"
    if handoff.is_file():
        print("\n--- Son Devir Kartı (Session-Handoff.md) ---")
        lines = handoff.read_text(encoding="utf-8", errors="replace").splitlines()
        for l in lines[:25]:
            print(l)
        if len(lines) > 25:
            print("... (devamı Session-Handoff.md içinde)")

    threads = COMPANION_DIR / "Threads.md"
    if threads.is_file():
        print("\n--- Aktif Konular (Threads.md) ---")
        lines = threads.read_text(encoding="utf-8", errors="replace").splitlines()
        active = False
        count = 0
        for l in lines:
            if re.match(r"^##\s+Active", l, re.IGNORECASE):
                active = True
                continue
            if active and re.match(r"^##\s+Closed", l, re.IGNORECASE):
                break
            if active and (l.startswith("### ") or "**Status:**" in l):
                print(l)
                count += 1
                if count >= 10:
                    break


def run_receipt(summary: str, ref: str | None = None) -> None:
    """Record a lightweight semantic receipt into today's daily log and handoff."""
    today = dt.date.today().strftime("%Y-%m-%d")
    now_str = dt.datetime.now().strftime("%H:%M")
    DAILY_DIR.mkdir(parents=True, exist_ok=True)
    daily_file = DAILY_DIR / f"{today}.md"

    entry = f"\n- **{now_str}** [Karar/Sonuç]: {summary}"
    if ref:
        entry += f" (Ref: `{ref}`)"

    if not daily_file.is_file():
        daily_file.write_text(f"# Günlük Log: {today}\n\n## Oturum Kayıtları\n", encoding="utf-8")

    with daily_file.open("a", encoding="utf-8") as f:
        f.write(entry + "\n")

    print(f"[receipt] Günlük loga işlendi: daily/{today}.md")

    handoff = COMPANION_DIR / "Session-Handoff.md"
    if handoff.is_file():
        content = handoff.read_text(encoding="utf-8", errors="replace")
        new_content = f"# Son Karar/Sonuç ({today} {now_str})\n\n{summary}\n"
        if ref:
            new_content += f"\n**Kaynak Referansı:** `{ref}`\n"
        new_content += f"\n---\n\n{content}"
        handoff.write_text(new_content[:4000], encoding="utf-8")
        print("[receipt] Session-Handoff.md güncellendi.")


def run_prompt(raw: str) -> None:
    """Transform a rough natural language request into a canonical 5-part agent prompt."""
    raw_lower = raw.lower()

    is_brain = any(k in raw_lower for k in ("beyin", "brain", "not", "daily", "companion", "hook", "last-session"))

    # Split goal from boundary on contrast conjunctions
    parts = re.split(r"\b(?:ama|fakat|ancak|lakin|sakın)\b", raw, flags=re.IGNORECASE)
    goal = parts[0].strip().rstrip(",.").capitalize()
    raw_boundaries = [p.strip() for p in parts[1:] if p.strip()]

    boundaries = []
    for b in raw_boundaries:
        clean_b = b.rstrip(".").capitalize()
        if clean_b:
            boundaries.append(clean_b)

    if not boundaries:
        boundaries.append("Mevcut çalışan testleri ve sözleşmeleri bozma; gereksiz mimari değişiklik yapma.")

    context_files = []
    if is_brain:
        context_files.append("🔮 850-Companion/Core.md")
        context_files.append("🔮 850-Companion/Kurallar.md")
    else:
        context_files.append("İlgili kaynak kod ve test dosyaları.")

    verification = []
    verification.append("Yapılan değişikliğin testini çalıştır ve hatasız çalıştığını doğrula.")

    print("\n" + "=" * 65)
    print(" İkinci Beyin / Avenox Standartlarinda Yapilandirilmis Ajan Promptu")
    print("=" * 65 + "\n")

    output = f"""[HEDEF]
{goal}

[SINIRLAR / DOKUNULMAYACAKLAR]
""" + "\n".join(f"- {b}" for b in boundaries) + f"""

[BAGLAM VE ILGILI DOSYALAR]
""" + "\n".join(f"- {f}" for f in context_files) + f"""

[PROTOKOL]
- Mikro yol tarifi bekleme; inisiyatif al, dogrudan ilgili dosyalari oku ve en temiz cozumu uygula.
- Eger geri donusu olmayan riskli bir durum (veri kaybi, imza kirilmasi) olusursa dur ve sor.

[DOGRULAMA]
""" + "\n".join(f"- {v}" for v in verification)

    print(output)
    print("\n" + "=" * 65)
    print("Not: Bu metni dogrudan kopyalayip Claude, Codex veya herhangi bir ajana iletebilirsiniz.\n")


def run_verify() -> None:
    """Test makbuzunu yenile: score, project_health ve memory_mcp bunu okur."""
    import system_verify
    data = system_verify.verify(VAULT_ROOT, timeout=600)
    print(f"[verify] {data.get('tests')} test, {data.get('failures')} başarısız, "
          f"{data.get('errors')} hata, {data.get('elapsed_seconds')} sn — makbuz yenilendi.")


def run_queue_unretire(text: str) -> None:
    """Emekliye ayrılan (retired) kayıtları memory_maintain üzerinden kuyruğa geri al."""
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    import _portalock
    import memory_maintain

    if len(memory_maintain.key(text)) < 3:
        print("[error] En az 3 karakterlik bir metin parçası gerekli.")
        sys.exit(1)

    registry_path = COMPANION_DIR / "Memory-Records.json"
    if not registry_path.is_file():
        print(f"[error] Kayıt defteri bulunamadı: {registry_path}")
        sys.exit(1)

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with (STATE_DIR / "maintenance.lock").open("a+") as lock:
        with _portalock.exclusive(lock):
            hit = memory_maintain.unretire_records(registry_path, text)

    if hit:
        print(f"[queue] Kuyruğa geri alındı ({len(hit)}): {', '.join(hit)}")
    else:
        print(f"[queue] Eşleşen retired kayıt bulunamadı: {text}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="echo",
        description="İkinci Beyin / Echo Second Brain Management CLI",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # doctor
    subparsers.add_parser("doctor", help="Sağlık ve durum teşhisi çalıştır.")

    # clean
    clean_p = subparsers.add_parser("clean", help="Kasa genelindeki ölü kilitleri ve .state altındaki eski dosyaları temizle.")
    clean_p.add_argument("--dry-run", action="store_true", help="Silmeden listele.")
    clean_p.add_argument("--locks", action="store_true", help="Kasa genelindeki sahipsiz kilitleri de süpür (yalnız kasa boştayken).")

    # search
    search_p = subparsers.add_parser("search", help="Notlar ve hafıza içinde FTS5 araması yap.")
    search_p.add_argument("query", help="Aranacak ifade.")
    search_p.add_argument("--limit", type=int, help="Sonuç sınırı.")
    search_p.add_argument("--type", dest="note_type",
                          help="Düz önek filtresi, ör. \"300-Projects\".")
    search_p.add_argument("--since", metavar="YYYY-MM-DD",
                          help="Yalnız frontmatter tarihi bu tarihten eski olmayan "
                               "notlar. Tarihi olmayan notlar girmez.")
    search_p.add_argument("--path", dest="path_glob", metavar="GLOB",
                          help="Yol glob kalıbı, ör. \"300-Projects/*VFS*\".")
    search_p.add_argument("--include-archive", action="store_true",
                          help="Arşivlenmiş (900-Archive) notları da ara.")
    search_p.add_argument("--json", action="store_true",
                          help="Makine okunur JSON çıktı.")


    # status
    subparsers.add_parser("status", help="Aktif thread ve son handoff durumunu göster.")

    # receipt
    receipt_p = subparsers.add_parser("receipt", help="Hafif karar/sonuç makbuzu yaz.")
    receipt_p.add_argument("summary", help="Kaydedilecek karar veya sonuç özeti.")
    receipt_p.add_argument("--ref", help="İlgili dosya veya kaynak referansı.")

    # makbuz
    makbuz_p = subparsers.add_parser("makbuz", help="Son oturum makbuzlarını göster (değişen dosyalar, geri alma planı).")
    makbuz_p.add_argument("--son", type=int, default=3, help="Kaç makbuz (varsayılan 3).")
    makbuz_p.add_argument("--plan", action="store_true", help="Geri alma planını da yaz.")

    # prompt
    prompt_p = subparsers.add_parser("prompt", help="Kaba istek metnini 5 parçalı profesyonel ajan promptuna dönüştür.")
    prompt_p.add_argument("text", help="Aklındaki kaba/salaş istek metni.")

    subparsers.add_parser("verify", help="Tüm testleri koş ve test makbuzunu yenile (~2 dk; panolar bunu okur).")

    # queue
    queue_p = subparsers.add_parser("queue", help="Kuyruk kayıtlarını yönet.")
    queue_sub = queue_p.add_subparsers(dest="queue_command", required=True)
    unretire_p = queue_sub.add_parser("unretire", help="Emekli (retired) kaydı kuyruğa geri al.")
    unretire_p.add_argument("text", help="Eşleşecek metin parçası.")

    args = parser.parse_args(argv)

    if args.command == "doctor":
        run_doctor()
    elif args.command == "clean":
        run_clean(dry_run=args.dry_run, all_locks=args.locks)
    elif args.command == "search":
        run_search(args.query, limit=args.limit, note_type=args.note_type,
                   since=args.since, path_glob=args.path_glob,
                   include_archive=args.include_archive, as_json=args.json)
    elif args.command == "status":
        run_status()
    elif args.command == "receipt":
        run_receipt(args.summary, ref=args.ref)
    elif args.command == "prompt":
        run_prompt(args.text)
    elif args.command == "makbuz":
        run_makbuz(args.son, plan=args.plan)
    elif args.command == "verify":
        run_verify()
    elif args.command == "queue" and args.queue_command == "unretire":
        run_queue_unretire(args.text)


if __name__ == "__main__":
    main()

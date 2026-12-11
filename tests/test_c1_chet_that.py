"""CHẾT THẬT: tiến trình đang chạy một lượt IM của nhóm bị SIGKILL giữa lượt; tiến trình Python MỚI (chỉ còn
sổ chính sách trên đĩa, nạp lại adapter từ đầu) nhận đúng hai thứ Hermes 0.22 làm sau khi gateway chết:
  - chạy tiếp lượt dở: sự kiện nội bộ chữ rỗng (run_startup._schedule_resume_pending_sessions) → cổng phải IM;
  - giao lại câu trả lời đã lưu: adapter.send với đầu RECOVERED_MARKER (delivery_ledger) NGOÀI lượt → không được vào nhóm.
Đối chứng: lượt ĐƯỢC NÓI bị giết thì cả hai đều được nói. Cần Hermes thật (chạy trong container hermes):
  docker exec -u 10000 -w /opt/data/plugins/zalo-user hermes /opt/hermes/.venv/bin/python3 tests/test_c1_chet_that.py
Không dùng dữ liệu thật: sổ ở /tmp, sidecar giả.
"""
import asyncio
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

HERMES = Path("/opt/hermes")
if not (HERMES / "gateway" / "platforms" / "base.py").exists():
    print("SKIP test_c1_chet_that: cần Hermes thật (chạy trong container hermes)")
    sys.exit(0)

DAY = Path(__file__).resolve()


async def con_a(mid: str, text: str, tag: bool, ra: Path) -> None:
    """Tiến trình A: bắt đầu một lượt rồi TỰ SIGKILL giữa lượt (handler đang ngủ 1,5 giây)."""
    import test_hermes_busy as h
    a = h.mo()
    await a._process_message(h.tin(mid, "951", text, tag=tag))
    for _ in range(100):                       # chờ lượt THẬT SỰ bắt đầu (handler đã nhận sự kiện)
        if a.calls:
            break
        await asyncio.sleep(0.05)
    # nguồn tin lưu như Hermes lưu origin của phiên (SessionSource.to_dict → from_dict lúc khởi động lại)
    ra.write_text(json.dumps({"source": a.sources[0].to_dict(), "cong": a.calls[0][1]}), encoding="utf-8")
    os.kill(os.getpid(), signal.SIGKILL)       # chết giữa lượt — không finally, không ghi gì thêm


async def con_b(vao: Path) -> None:
    """Tiến trình B (gateway mới): chỉ có sổ trên đĩa + nguồn tin dựng lại như Hermes."""
    import test_hermes_busy as h
    from gateway.delivery_ledger import RECOVERED_MARKER
    from gateway.platforms.base import MessageEvent, MessageType
    from gateway.session import SessionSource
    du = json.loads(vao.read_text(encoding="utf-8"))
    du["source"] = SessionSource.from_dict(du["source"])
    s = h.GhiSidecar()
    b = h.mo()
    b._sidecar = s
    await b.send(h.NHOM, RECOVERED_MARKER + "Câu trả lời đã lưu trước khi chết.")
    await b.handle_message(MessageEvent(text="", message_type=MessageType.TEXT, source=du["source"], internal=True))
    await h.cho_xong(b, 1)
    print(json.dumps({"gui_lai": s.gui, "cong_chay_tiep": [x for _, x in b.calls], "module_moi": h.module._core._TURN_POLICY_AT_START is not None}))


def chay_con(*a: str, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(DAY), *a], env=env, capture_output=True, text=True, timeout=120, cwd=str(DAY.parent))


def main() -> int:
    dat = hong = 0

    def ok(dk: bool, mo_ta: str) -> None:
        nonlocal dat, hong
        dat, hong = dat + bool(dk), hong + (not dk)
        print(("PASS " if dk else "FAIL ") + mo_ta)

    for ten, text, tag, mong_noi in (("IM", "việc-chết-thật ambient đang làm", False, False),
                                      ("ĐƯỢC NÓI", "@trợ lý câu-hỏi-chết-thật tổng hợp giúp", True, True)):
        tmp = Path(tempfile.mkdtemp(prefix="c1-chet-"))
        env = dict(os.environ, ZALO_USER_TURN_POLICY_PATH=str(tmp / "turn-policy.json"), PYTHONPATH=str(DAY.parent))
        ra = tmp / "nguon.json"
        a = chay_con("--con-a", f"m-{ten}", text, "1" if tag else "0", str(ra), env=env)
        ok(a.returncode == -signal.SIGKILL and ra.exists(),
           f"[{ten}] tiến trình A chết THẬT bằng SIGKILL giữa lượt (rc={a.returncode}) {a.stderr[-300:] if a.returncode != -9 else ''}")
        if not ra.exists():
            continue
        ok((tmp / "turn-policy.json").exists(), f"[{ten}] sổ chính sách lượt đã nằm trên đĩa trước khi chết")
        b = chay_con("--con-b", str(ra), env=env)
        dong = [x for x in b.stdout.splitlines() if x.startswith("{")]
        kq = json.loads(dong[-1]) if dong else {}
        ok(b.returncode == 0 and kq.get("module_moi") is True, f"[{ten}] tiến trình B mới chạy được, chụp sổ lúc khởi động {b.stderr[-300:]}")
        if mong_noi:
            ok(len(kq.get("gui_lai", [])) == 1, f"[{ten}] câu giao lại sau khi chết được gửi — {kq.get('gui_lai')}")
            ok(kq.get("cong_chay_tiep", [None])[:1] == [True], f"[{ten}] lượt chạy tiếp được nói — {kq.get('cong_chay_tiep')}")
        else:
            ok(kq.get("gui_lai") == [], f"[{ten}] câu giao lại sau khi chết KHÔNG vào nhóm — {kq.get('gui_lai')}")
            ok(kq.get("cong_chay_tiep", [None])[:1] == [False], f"[{ten}] lượt chạy tiếp vẫn IM — {kq.get('cong_chay_tiep')}")
    print(f"== {dat} PASS / {hong} FAIL")
    return 1 if hong else 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--con-a":
        asyncio.run(con_a(sys.argv[2], sys.argv[3], sys.argv[4] == "1", Path(sys.argv[5])))
    elif len(sys.argv) > 1 and sys.argv[1] == "--con-b":
        asyncio.run(con_b(Path(sys.argv[2])))
    else:
        sys.exit(main())

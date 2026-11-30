"""오케스트레이터 — 채널들을 **순차**로 돌리고, 한 채널 실패가 다음을 막지 않게 한다.

순차인 이유: 같은 영상·같은 캡션을 동시에 여러 플랫폼에 던지면 중복 판정과
레이트리밋이 겹친다. 그리고 사람이 로그를 위에서 아래로 읽을 수 있어야 한다.

중복 방지: 원장(state/publish_log.jsonl)에 같은 job.id·channel 이 OK로 있으면 건너뛴다.
"""
from __future__ import annotations

from datetime import datetime

from . import log
from .channels import NAMES, build
from .channels.base import ChannelResult, Outcome


def run_channels(job, channels: list[str] | None = None, mode: str = "dry", *,
                 http=None, page_factory=None, session_path: str | None = None,
                 progress=None, skip_published: bool = True, sleep=None) -> dict:
    channels = list(channels or job.channels or NAMES)
    mode = mode if mode in ("dry", "draft", "live") else "dry"
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + (job.id or "job")[:24]
    results: list[ChannelResult] = []

    for name in channels:
        if name not in NAMES:
            results.append(ChannelResult(name, name, Outcome.NOT_SUPPORTED,
                                         detail=f"지원하지 않는 채널: {name}"))
            continue
        if skip_published:
            prior = log.already_published(job.id, name)
            if prior and mode == "live":
                results.append(ChannelResult(name, name, Outcome.SKIPPED,
                                             detail=f"이미 게시된 기록이 있다: {prior.get('url') or prior.get('remote_id')}",
                                             url=prior.get("url", ""), evidence="publish_log.jsonl"))
                continue
        kwargs = {}
        if name.startswith("naver"):
            kwargs = {"page_factory": page_factory, "session_path": session_path}
        elif http is not None:
            kwargs = {"http": http}
        if sleep is not None and name in ("threads", "instagram"):
            kwargs["sleep"] = sleep
        channel = build(name, **kwargs)
        try:
            if name in ("naver_clip", "naver_blog"):
                result = channel.publish(job, mode=mode)
            else:
                result = channel.publish(job, dry_run=(mode != "live"),
                                         allow_publish=(mode == "live"))
        except Exception as exc:  # noqa: BLE001 — 한 채널 예외가 전체를 멈추지 않는다
            result = ChannelResult(name, channel.label, Outcome.FAILED,
                                   detail=f"{type(exc).__name__}: {exc}")
        if mode == "draft" and result.outcome is Outcome.DRY_RUN and name not in ("naver_clip", "naver_blog"):
            result.detail += " (draft 모드에서는 API 채널을 보내지 않는다)"
        results.append(result)
        log.append({"run": run_id, "job": job.id, "channel": name,
                    "outcome": result.outcome.value, "detail": result.detail,
                    "remote_id": result.remote_id, "url": result.url, "mode": mode})
        if progress:
            progress(result)

    summary = {
        "run_id": run_id, "job": job.id, "mode": mode,
        "channels": len(results),
        "ok": sum(1 for r in results if r.outcome is Outcome.OK),
        "dry_run": sum(1 for r in results if r.outcome is Outcome.DRY_RUN),
        "needs_action": sum(1 for r in results if r.outcome in (
            Outcome.NEEDS_CONFIG, Outcome.NEEDS_SESSION, Outcome.NEEDS_PUBLIC_URL)),
        "unconfirmed": sum(1 for r in results if r.outcome is Outcome.UNCONFIRMED),
        "failed": sum(1 for r in results if r.outcome is Outcome.FAILED),
        "skipped": sum(1 for r in results if r.outcome is Outcome.SKIPPED),
    }
    payload = {"summary": summary, "job": job.to_dict(),
               "results": [r.to_dict() for r in results]}
    path = log.write_run(run_id, payload)
    payload["path"] = path
    return payload

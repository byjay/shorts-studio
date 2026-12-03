"""오케스트레이터 — 채널들을 **순차**로 돌리고, 한 채널 실패가 다음을 막지 않게 한다.

순차인 이유: 같은 영상·같은 캡션을 동시에 여러 플랫폼에 던지면 중복 판정과
레이트리밋이 겹친다. 그리고 사람이 로그를 위에서 아래로 읽을 수 있어야 한다.

중복 방지: 원장(state/publish_log.jsonl)에 같은 job.id·channel 이 OK로 있으면 건너뛴다.

사람 몫은 숨기지 않는다: checkpoint 채널은 브라우저를 열지 않고 SKIPPED,
세션·설정·공개URL·미확인 결과는 state/human_tasks.json 에 쌓인다.
"""
from __future__ import annotations

from datetime import datetime

from . import human_tasks, log, policy
from .channels import KIND, NAMES, build
from .channels.base import ChannelResult, Outcome


def _skip_checkpoint(name: str) -> ChannelResult:
    rule = policy.checkpoint(name) or {}
    channel = build(name)
    result = ChannelResult(name, channel.label, Outcome.SKIPPED,
                           detail=f"{rule.get('reason', 'checkpoint 채널')} 자동 발행 건너뜀",
                           human_kind="checkpoint", human_action=rule.get("action", ""),
                           evidence="policy: publish/policy.py")
    human_tasks.from_result(result, action=rule.get("action", ""))
    return result


def run_channels(job, channels: list[str] | None = None, mode: str = "dry", *,
                 http=None, page_factory=None, session_path: str | None = None,
                 headless: bool = True, progress=None, skip_published: bool = True,
                 sleep=None, auto_tasks: bool = True) -> dict:
    channels = list(channels or job.channels or NAMES)
    mode = mode if mode in ("dry", "draft", "live") else "dry"
    # 설명란에 제품 링크·대가성 문구를 보장한다(어느 호출자든 같은 문장).
    from .affiliate import apply_description_guarantee

    apply_description_guarantee(job, channels)
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + (job.id or "job")[:24]
    results: list[ChannelResult] = []
    tasks: list[dict] = []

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
        if policy.checkpoint(name):
            result = _skip_checkpoint(name)
            results.append(result)
            if auto_tasks:
                task = human_tasks.from_result(result, action=policy.checkpoint(name).get("action", ""))
                if task:
                    tasks.append(task)
            log.append({"run": run_id, "job": job.id, "channel": name,
                        "outcome": result.outcome.value, "detail": result.detail,
                        "remote_id": "", "url": "", "mode": mode})
            if progress:
                progress(result)
            continue
        kwargs = {}
        if KIND.get(name) == "browser":
            kwargs = {"page_factory": page_factory, "session_path": session_path,
                      "headless": headless}
        elif http is not None:
            kwargs = {"http": http}
        if sleep is not None and name in ("threads", "instagram", "threads_web"):
            kwargs["sleep"] = sleep
        channel = build(name, **kwargs)
        try:
            if KIND.get(name) == "browser":
                result = channel.publish(job, mode=mode)
            else:
                result = channel.publish(job, dry_run=(mode != "live"),
                                         allow_publish=(mode == "live"))
        except Exception as exc:  # noqa: BLE001 — 한 채널 예외가 전체를 멈추지 않는다
            result = ChannelResult(name, channel.label, Outcome.FAILED,
                                   detail=f"{type(exc).__name__}: {exc}")
        if mode == "draft" and result.outcome is Outcome.DRY_RUN and KIND.get(name) == "api":
            result.detail += " (draft 모드에서는 API 채널을 보내지 않는다)"
        if auto_tasks:
            task = human_tasks.from_result(result, job=job.id)
            if task:
                tasks.append(task)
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
        "human_tasks": len(tasks),
    }
    # 채널마다 같은 키로 댓글·고정 결과를 돌려준다(YouTube·인스타·클립 한 표에 모은다).
    comments = comment_rows(results)
    summary["comments"] = comment_summary(comments)
    payload = {"summary": summary, "job": job.to_dict(),
               "results": [r.to_dict() for r in results],
               "comments": comments,
               "human_tasks": [t.get("id") for t in tasks]}
    path = log.write_run(run_id, payload)
    payload["path"] = path
    return payload


def comment_rows(results: list[ChannelResult]) -> list[dict]:
    """YouTube·인스타·클립의 댓글·고정 결과를 같은 키의 행으로 모은다."""
    from .pin_queue import STATUS_LABEL

    rows: list[dict] = []
    for result in results:
        payload = result.payload or {}
        if "pin" not in payload and "comment" not in payload:
            continue
        pin = str(payload.get("pin") or "")
        rows.append({
            "channel": result.channel, "label": result.label,
            "outcome": result.outcome.value,
            "post_id": result.remote_id, "url": result.url,
            "comment": str(payload.get("comment") or ""),
            "comment_id": str(payload.get("comment_id") or ""),
            "pin": pin, "pin_label": STATUS_LABEL.get(pin, pin),
            "detail": str(payload.get("pin_detail") or "")[:300],
            "text": str(payload.get("pinned_comment") or ""),
            "queued": bool(pin and pin not in ("pinned", "planned", "skipped")),
        })
    return rows


def comment_summary(rows: list[dict]) -> dict:
    """댓글·고정 요약 — '고정 확인'과 '사람이 해야 함'을 섞지 않는다."""
    return {
        "channels": len(rows),
        "comment_posted": sum(1 for r in rows if r["comment"] == "posted"),
        "pinned": sum(1 for r in rows if r["pin"] == "pinned"),
        "planned": sum(1 for r in rows if r["pin"] == "planned"),
        "queued": sum(1 for r in rows if r["queued"]),
        "no_link": sum(1 for r in rows if r["pin"] == "no_link"),
    }

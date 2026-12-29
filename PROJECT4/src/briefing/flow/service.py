"""실행 시작, 승인 처리, 재시작 복구, 예약 실행."""
import asyncio
import logging
import uuid
from datetime import datetime, timedelta

from langgraph.types import Command

from briefing.flow.audit import KST, describe
from briefing.flow.graph import Flow
from briefing.models import RunStatus as S

log = logging.getLogger("briefing")
MISSED_AFTER = timedelta(minutes=10)  # 이보다 늦게 깨어난 예약 회차는 건너뛴다
FINISHED = {S.SUCCEEDED, S.REJECTED, S.FAILED, S.COMPENSATED, S.MANUAL_REQUIRED}


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class RunService:
    """서버 프로세스 1개(worker 1개)를 전제로 한다."""

    def __init__(self, flow: Flow, checkpointer):
        self.flow, self.store, self.audit = flow, flow.store, flow.audit
        self.graph = flow.build(checkpointer)
        self.locks: dict[str, asyncio.Lock] = {}

    @staticmethod
    def _config(run_id: str) -> dict:
        return {"configurable": {"thread_id": run_id}}

    def _lock(self, run_id: str) -> asyncio.Lock:
        return self.locks.setdefault(run_id, asyncio.Lock())

    async def _invoke(self, run_id: str, payload) -> None:
        try:
            # sync: 다음 노드로 가기 전에 체크포인트 저장을 끝낸다
            await self.graph.ainvoke(payload, self._config(run_id), durability="sync")
        except Exception as error:
            self.audit.write("service", run_id=run_id, result="graph_error", error=describe(error))
            raise

    async def start(self, *, slot: str = "", trigger: str = "manual", now: datetime | None = None) -> dict:
        date = (now or datetime.now(KST)).astimezone(KST).date().isoformat()
        event_key = f"briefing:{date}" + (f":{slot}" if slot else "")
        row, created = self.store.create_run(f"run-{uuid.uuid4().hex[:16]}", event_key)
        run_id = row["run_id"]
        self.audit.write("trigger", run_id=run_id, event_key=event_key, operation=trigger,
                         result="created" if created else "duplicate",
                         transition="->RECEIVED" if created else None)
        if created:
            async with self._lock(run_id):
                await self._invoke(run_id, {
                    "run_id": run_id, "event_key": event_key, "date": date, "status": S.RECEIVED.value,
                    "briefing": None, "plan": [], "risks": [], "approval": None, "completed": [], "refs": {},
                    "errors": [], "retries": {}, "compensation": [], "manual": None,
                })
        return {**await self.view(run_id), "duplicate": not created}

    async def view(self, run_id: str) -> dict:
        row = self.store.get_run(run_id)
        if not row:
            raise NotFound("실행을 찾을 수 없습니다.")
        state = (await self.graph.aget_state(self._config(run_id))).values
        base = {"run_id": run_id, "event_key": row["event_key"], "created_at": row["created_at"]}
        if state:
            return {**state, **base}
        status, errors = row["status"], []
        busy = run_id in self.locks and self.locks[run_id].locked()
        if not busy:  # 체크포인트가 사라짐(메모리 모드에서 서버 재시작)
            errors = ["체크포인트가 없어 이어서 실행할 수 없습니다. 새 slot으로 다시 시작하세요."]
            if status in (S.EXECUTING, S.COMPENSATING):
                status = S.MANUAL_REQUIRED.value
                errors.append("외부에 일부 객체가 남았을 수 있습니다. 감사로그의 run_id로 확인하세요.")
            elif status not in FINISHED:
                status = S.FAILED.value
        return {**base, "status": status, "errors": errors}

    async def decide(self, run_id: str, action: str, approver_id: str, comment: str = "") -> dict:
        if not self.store.get_run(run_id):
            raise NotFound("실행을 찾을 수 없습니다.")
        lock = self._lock(run_id)
        if lock.locked():
            self._refused(run_id, action, approver_id, "처리 중")
            raise Conflict("같은 실행을 처리 중입니다. 잠시 후 조회하세요.")
        async with lock:
            previous = self.store.get_approval(run_id)
            if not previous:
                status = (await self.view(run_id))["status"]
                # 지금 lock을 잡고 있으므로 view가 '처리 중'으로 보지 않게 체크포인트도 확인한다
                snapshot = await self.graph.aget_state(self._config(run_id))
                if not snapshot.values:
                    status = "체크포인트 없음"
                if status != S.WAITING_APPROVAL or not snapshot.interrupts:
                    self._refused(run_id, action, approver_id, f"상태 {status}")
                    raise Conflict(f"승인 대기 상태가 아닙니다(현재 {status}).")
                if not self.store.claim_approval(run_id, action, approver_id, comment):
                    previous = self.store.get_approval(run_id)
            if previous and previous["action"] != action:
                self._refused(run_id, action, approver_id, "이전 결정과 다름")
                raise Conflict(f"이미 {previous['action']}로 처리된 실행입니다.")
            # 저장만 되고 재개 전에 멈췄던 경우에는 여기서 이어서 처리한다
            resumed = await self._resume(run_id)
            if not resumed:
                self.audit.write("approval", run_id=run_id, decision=action, approver=approver_id,
                                 result="duplicate_ignored")
        return {**await self.view(run_id), "duplicate": not resumed}

    def _refused(self, run_id: str, action: str, approver_id: str, why: str) -> None:
        self.audit.write("approval", run_id=run_id, decision=action, approver=approver_id,
                         result=f"refused: {why}")

    async def _resume(self, run_id: str) -> bool:
        """승인 대기 중이고 저장된 결정이 있으면 재개한다."""
        approval = self.store.get_approval(run_id)
        snapshot = await self.graph.aget_state(self._config(run_id))
        if not approval or not snapshot.interrupts:
            return False
        await self._invoke(run_id, Command(resume={key: approval[key] for key in ("action", "approver_id", "comment")}))
        return True

    async def recover(self) -> None:
        """서버가 노드 실행 중에 꺼졌던 실행을 이어간다(영속 체크포인터에서만 의미가 있다)."""
        # 저장소의 status는 노드 안에서 체크포인트보다 먼저 바뀐다. 끝났는지는 체크포인트(next)로만 판단한다.
        for row in self.store.all_runs():
            run_id = row["run_id"]
            try:
                async with self._lock(run_id):
                    snapshot = await self.graph.aget_state(self._config(run_id))
                    if not snapshot.next:
                        continue
                    self.audit.write("recover", run_id=run_id, event_key=row["event_key"],
                                     result=f"next={','.join(snapshot.next)}")
                    if snapshot.interrupts:
                        await self._resume(run_id)
                    else:
                        await self._invoke(run_id, None)
            except Exception as error:
                log.error("복구 실패 %s: %s", run_id, describe(error))


def parse_time(value: str) -> tuple[int, int]:
    parsed = datetime.strptime(value, "%H:%M")
    return parsed.hour, parsed.minute


def next_run(now: datetime, schedule_time: str) -> datetime:
    """now 이후의 다음 예약 시각(KST)."""
    hour, minute = parse_time(schedule_time)
    now = now.astimezone(KST)
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return target if target > now else target + timedelta(days=1)


async def scheduler(service: RunService, schedule_time: str) -> None:
    """매일 1번 실행. 서버가 꺼져 있었거나 PC가 절전이던 회차는 따라잡지 않는다."""
    target = next_run(datetime.now(KST), schedule_time)
    while True:
        log.info("다음 예약 실행: %s", target.isoformat())
        while (left := (target - datetime.now(KST)).total_seconds()) > 0:
            await asyncio.sleep(min(left, 30))  # PC 절전 후에도 시각을 다시 확인
        try:
            if datetime.now(KST) - target > MISSED_AFTER:
                service.audit.write("scheduler", operation="missed", result=target.isoformat())
            else:
                service.audit.write("scheduler", operation="scheduled_trigger", result=target.isoformat())
                await service.start(trigger="schedule", now=target)
        except Exception as error:
            log.error("예약 실행 실패: %s", describe(error))
        target = next_run(max(datetime.now(KST), target), schedule_time)

import asyncio
import random
from datetime import date, datetime, time, timedelta

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star

from .status import period_window, status_prompt


class BodyStatus(Star):
    def __init__(self, context: Context, config: dict):
        super().__init__(context)
        self.config = dict(config)
        try:
            last_start = str(self.config.get('last_start') or self.config.get('anchor') or '').strip()
            if last_start:
                date.fromisoformat(last_start)
        except ValueError:
            logger.warning('身体状况：生理期首日格式无效，请在配置中填写 YYYY-MM-DD；本次加载跳过生理期。')
            self.config['period_enabled'] = False
        self.lock = asyncio.Lock()
        self.last_status = ''
        self.rounds = {}
        self.midnight_task = None

    async def _refresh_locked(self):
        saved = await self.get_kv_data('timeline', {})
        state = dict(saved)
        now = datetime.now()
        text = status_prompt(self.config, state, now, random.random)
        if state != saved:
            await self.put_kv_data('timeline', state)
        if text != self.last_status:
            self.rounds.clear()
            self.last_status = text
        return now

    async def initialize(self):
        async with self.lock:
            if self.midnight_task is None:
                now = await self._refresh_locked()
                self.midnight_task = asyncio.create_task(self._midnight_loop(now.date()))

    async def _midnight_loop(self, refreshed_day):
        while True:
            midnight = datetime.combine(refreshed_day + timedelta(days=1), time.min)
            delay = midnight.timestamp() - datetime.now().timestamp()
            if delay > 0:
                await asyncio.sleep(delay)
                continue
            try:
                async with self.lock:
                    refreshed_day = (await self._refresh_locked()).date()
            except Exception:
                logger.exception('身体状况：午夜更新失败，一分钟后重试。')
                await asyncio.sleep(60)

    async def terminate(self):
        if self.midnight_task is not None:
            self.midnight_task.cancel()
            try:
                await self.midnight_task
            except asyncio.CancelledError:
                pass
            self.midnight_task = None

    @filter.command('身体状态')
    async def body_status(self, event: AstrMessageEvent):
        async with self.lock:
            now = await self._refresh_locked()
            state = await self.get_kv_data('timeline', {})
            today = now.date()
        ts = now.timestamp()
        if state.get('start', 0) <= ts < state.get('end', 0):
            until = datetime.fromtimestamp(state['end'])
            health = f'生病中，{until:%m-%d %H:%M} 康复（剩余 {int((state["end"] - ts) // 3600)} 小时）'
        else:
            health = '健康'
        if self.config['period_enabled']:
            start, end, _ = period_window(self.config, state, today)
            if start <= today < end:
                period = f'生理期第 {(today - start).days + 1} 天，共 {self.config["days"]} 天，{end} 零点结束'
            else:
                period = f'不在生理期，下次预计 {start} 开始'
        else:
            period = '生理期模拟未启用'
        yield event.plain_result(f'{today} 身体状态：{health}；{period}。')

    @filter.command('生理期预测')
    async def predict_period(self, event: AstrMessageEvent):
        if not self.config['period_enabled']:
            yield event.plain_result('生理期模拟未启用。')
            return
        async with self.lock:
            saved = await self.get_kv_data('timeline', {})
            state = dict(saved)
            today = date.today()
            start, end, _ = period_window(self.config, state, today)
            if state != saved:
                await self.put_kv_data('timeline', state)
        days = max(1, int(self.config['days']))
        cycle = max(1, int(self.config['cycle']))
        in_period = start <= today < end
        label = '本次' if in_period else '下次'
        lines = [f'{label}（第 1 次）：{start} 至 {start + timedelta(days=days - 1)}（持续 {days} 天，周期 {cycle} 天）']
        for i in range(1, 4):
            s = start + timedelta(days=i * cycle)
            last = s + timedelta(days=days - 1)
            lines.append(f'第 {i + 1} 次：{s} 至 {last}')
        yield event.plain_result('生理期预测（本地日期）：\n' + '\n'.join(lines))

    @filter.on_llm_request()
    async def on_request(self, event: AstrMessageEvent, req: ProviderRequest):
        async with self.lock:
            await self._refresh_locked()
            text = self.last_status
            if not text:
                return
            key = (event.unified_msg_origin, getattr(req.conversation, 'cid', None))
            interval = max(0, self.config.get('remind_rounds', 3))
            elapsed = self.rounds.get(key)
            if elapsed is not None and (interval == 0 or elapsed + 1 < interval):
                if interval:
                    self.rounds[key] = elapsed + 1
                return
            self.rounds[key] = 0
            req.system_prompt = (req.system_prompt or '') + '\n' + text

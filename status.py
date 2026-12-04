from datetime import date, datetime, timedelta


def period_window(config, state, today):
    last_start = str(config.get('last_start') or config.get('anchor') or '').strip()
    anchor = date.fromisoformat(last_start or state.setdefault('anchor', today.isoformat()))
    cycle = timedelta(days=max(1, config['cycle']))
    duration = min(cycle, timedelta(days=max(1, config['days'])))
    start = anchor + max(0, (today - anchor) // cycle) * cycle
    if today >= start + duration:
        start += cycle
    return start, start + duration, start + cycle


def status_prompt(config, state, now, draw):
    """Advance the shared timeline on demand; return only currently active prompts."""
    ts = now.timestamp()
    today = now.date()
    parts = []
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    if state.get('checked_date') != today.isoformat():
        state['checked_date'] = today.isoformat()
        if midnight >= state.get('end', 0) and draw() * 100 < config['chance_percent']:
            state['start'] = midnight
            state['end'] = midnight + max(1, config['hours']) * 3600

    if state.get('start', 0) <= ts < state.get('end', 0):
        start = datetime.fromtimestamp(state['start'])
        end = datetime.fromtimestamp(state['end'])
        parts.append(f"你生病({start:%m-%d %H:%M}至{end:%m-%d %H:%M})：{config['sick_prompt']}")

    if config['period_enabled']:
        start, end, _ = period_window(config, state, today)
        if start <= today < end:
            parts.append(f"你在生理期({start:%m-%d}至{end:%m-%d}零点)：{config['period_prompt']}")
    return '\n'.join(parts)

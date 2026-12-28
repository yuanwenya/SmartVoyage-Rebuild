"""E06 单人单程教学行程，不执行预订。"""
from datetime import datetime, date, timedelta, time
from decimal import Decimal, InvalidOperation
from SmartVoyage.services.storage import transaction
from SmartVoyage.knowledge.client import lookup, citations


def parse(data):
    # 模型只抽取需求，金额与日期交给程序核对。
    # 拒绝模型返回的非对象结构。
    if not isinstance(data, dict):
        raise ValueError
    for key in ("origin","city","place"):
        if not isinstance(data.get(key),str) or not 1 <= len(data[key].strip()) <= 50:
            raise ValueError
    start = date.fromisoformat(str(data.get("start")))
    days = data.get("days")
    if type(days) is not int or not 1 <= days <= 7 or start.year > 9998:
        raise ValueError
    try:
        # 使用十进制处理金额，避免浮点数累积误差。
        amount = Decimal(str(data.get("budget")))
        if not amount.is_finite() or not 0 < amount <= 10000000 or amount.as_tuple().exponent < -2:
            raise ValueError
    except InvalidOperation as exc:
        raise ValueError from exc
    # 预算统一转为整数分，展示时再还原为元。
    return start, days, int(amount*100)


def facts(data, start, days):
    # 固定参数化只读查询，天气按目的地和日期对齐。
    with transaction() as cur:
        cur.execute("SELECT fx_date,text_day FROM weather_data WHERE city=%s "
                    "AND fx_date >= %s AND fx_date < %s",
                    (data["city"], start, start+timedelta(days=days)))
        weather = {r["fx_date"]:r["text_day"] for r in cur.fetchall()}
        # 只取有余票的直达单程，明确保留价格来源和记录编号。
        args = (data["origin"],data["city"],start,start+timedelta(days=1))
        cur.execute("""SELECT 'flight_tickets' src,id,flight_number code,cabin_type seat,
                       departure_time,arrival_time,price FROM flight_tickets
                       WHERE departure_city=%s AND arrival_city=%s AND departure_time >= %s
                       AND departure_time < %s AND remaining_seats>0
                       UNION ALL SELECT 'train_tickets',id,train_number,seat_type,
                       departure_time,arrival_time,price FROM train_tickets
                       WHERE departure_city=%s AND arrival_city=%s AND departure_time >= %s
                       AND departure_time < %s AND remaining_seats>0
                       ORDER BY price,departure_time,src,id LIMIT 1""",args+args)
        return weather, cur.fetchone()


def money(cents):
    return f"{Decimal(cents)/100:.2f} 元"


def make_trip(data):
    start, days, total = parse(data)
    end = start+timedelta(days=days-1)
    # 整段旅程都必须在原文有效期内。
    hits = [h for h in lookup(data["place"]+" 开放时间 预约 步行路线")
            if h["until"] >= int(end.strftime("%Y%m%d"))]
    if not any("步行" in h["text"] for h in hits):
        return "input_required","缺少行程期间有效的攻略，请提供已入库景点。"
    weather, ticket = facts(data,start,days)
    lines = [f'**单人行程草案（虚构教学）** {data["origin"]} → {data["city"]} · {data["place"]} · '
             f'{start} 起 {days} 天 · 总预算 {money(total)}']
    if ticket:
        cost = int(ticket["price"]*100)
        lines.append(f'去程 {ticket["code"]} {ticket["seat"]} {ticket["departure_time"]} → '
                     f'{ticket["arrival_time"]}，{money(cost)}（本地 MySQL 样例 '
                     f'{ticket["src"]} #{ticket["id"]}，非实时）')
        # 交通已经超出总额时停止，不分配负数。
        if cost > total:
            return "input_required", "\n\n".join(lines+[f"单程已超预算 {money(cost-total)}，请调整日期或总预算。"])
    else:
        cost = 0
        lines.append("未查到去程价格，交通费待核实。每日额度须覆盖未报价交通，不能据此判断预算充足。")

    # 先扣除已知交通，再按分均摊，余下的分依次分给前几天。
    base, extra = divmod(total-cost,days)
    refs = " ".join(f"[{i}]" for i in range(1,len(hits)+1))
    visited = False
    for i in range(days):
        day = start+timedelta(days=i)
        sky = weather.get(day)
        # 前 extra 天各多分一分钱，确保所有日预算之和等于总额。
        daily = base + int(i<extra)
        activity = "自由安排，预留返程时间" if i==days-1 else "市区自由活动，另核实开放时间"
        # 16 点后到达时保守预留交通时间，不安排当日步行。
        if ticket and ticket["arrival_time"] >= datetime.combine(day,time(16)):
            activity = "在途或抵达休整"
        elif sky and any(w in sky for w in ("雨","雪","雷","暴")):
            activity = "改为室内活动，户外步行顺延"
        elif any("周一全天闭园" in h["text"] for h in hits) and day.weekday()==0:
            activity = "周一闭园，改为市区自由活动 "+refs
        # 同一景点只安排一次，避免重复游览。
        elif not visited:
            activity = f'确认天气、到达时间与预约后游览{data["place"]}，按原文路线步行 {refs}'
            visited = True
        transit = money(cost) if i==0 and ticket else ("待核实" if i==0 else "未另计")
        lines.append(f'第{i+1}天 {day} · 天气 {sky or "待核实"}（本地 weather_data） · {activity}。'
                     f'去程 {transit}，可用额度 {money(daily)}，当日预算 {money(daily+(cost if i==0 else 0))}')
    if not visited:
        lines.append("暂无合适游览日，请调整出行日期。")
    lines += ["餐饮、住宿、门票和返程均未报价，请在可用额度内另行核实。可继续说“改为三天，总预算改为 4000 元”。",
              citations(hits)]
    return "completed","\n\n".join(lines)

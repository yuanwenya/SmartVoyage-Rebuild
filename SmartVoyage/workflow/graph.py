from pathlib import Path
from langgraph.types import Command
from langgraph.graph import START, END, StateGraph
from langgraph.checkpoint.sqlite import SqliteSaver
from .state import State
from .nodes import Nodes

DB = Path(__file__).resolve().parents[1] / "runtime" / "workflow.sqlite"


def planned(s: State):
    if "status" in s:
        return END  # 缺参、越界和非法意图不分发。
    if "itinerary" in s["intents"]:
        return "itinerary"  # 只读规划不经过订单节点。
    return "query" if any(i not in ("order", "attraction") for i in s["intents"]) else "collect"


def remaining(s: State):
    for name in ("order", "attraction"):
        if name in s["intents"] and name not in s["results"]:
            return "retrieve" if name == "attraction" else name  # 跳过已执行或已明确禁止的任务。
    return "finish"


def build(nodes: Nodes, saver=None, pause=None):
    graph = StateGraph(State)
    for name in ("plan", "query", "collect", "order", "approve", "retrieve", "attraction", "itinerary", "finish"):
        graph.add_node(name, getattr(nodes, name))
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", planned, [END, "query", "collect", "itinerary"])
    graph.add_edge("itinerary", "finish")
    graph.add_edge("query", "collect")
    graph.add_conditional_edges("collect", remaining, ["order", "retrieve", "finish"])
    graph.add_conditional_edges("order", lambda s: "approve" if s.get("quote") else remaining(s),
                                ["approve", "retrieve", "finish"])
    graph.add_conditional_edges("approve", remaining, ["retrieve", "finish"])
    graph.add_conditional_edges("retrieve", lambda s: "finish" if "attraction" in s["results"] else "attraction",
                                ["finish", "attraction"])
    graph.add_edge("attraction", "finish")
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=saver, interrupt_after=pause)


def run(nodes, inputs, thread_id=None, resume=False, decision=None):
    if thread_id is None:
        if resume:
            raise ValueError("恢复需要运行编号")
        return build(nodes).invoke(inputs)  # 本地入口不保存用户对话。
    DB.parent.mkdir(parents=True, exist_ok=True)
    config = {"configurable": {"thread_id": thread_id}}
    with SqliteSaver.from_conn_string(str(DB)) as saver:
        graph = build(nodes, saver)
        snapshot = graph.get_state(config)
        if decision is not None:
            # 只接受原用户、原运行、原版本对应的暂停点。
            q = snapshot.values.get("quote", {})
            if (snapshot.next != ("approve",) or not snapshot.interrupts
                    or q.get("owner") != thread_id.split(":")[0] or q.get("version") != decision["version"]):
                raise RuntimeError("报价检查点不匹配")
            return graph.invoke(Command(resume=decision), config, durability="sync")
        if resume:
            if snapshot.next == ("approve",) and snapshot.values.get("quote"):
                if snapshot.interrupts:
                    return snapshot.values
                return graph.invoke(None, config, durability="sync")
            if not snapshot.next and "status" in snapshot.values:
                return snapshot.values  # 图已完成，MySQL 尚未提交。
            if snapshot.next not in (("itinerary",), ("query",), ("collect",), ("retrieve",), ("attraction",), ("finish",)):
                raise RuntimeError("缺少安全检查点或订单执行结果未知")
            # 恢复不允许触发新的订单调用，也不重发已提交但尚未保存回执的订单。
            if "order" in snapshot.values["intents"] and "order" not in snapshot.values["results"]:
                raise RuntimeError("中断订单须核实")
        elif snapshot.values or snapshot.next:
            raise RuntimeError("运行编号已经使用")
        if resume and snapshot.next == ("attraction",):
            # 检查点可能跨越索引换版或过期日期，恢复生成前重新核验。
            update = nodes.retrieve(snapshot.values)
            graph.update_state(config, update, as_node="retrieve")
        return graph.invoke(None if resume else inputs, config, durability="sync")


def discard(thread_id):
    with SqliteSaver.from_conn_string(str(DB)) as saver:
        saver.delete_thread(thread_id)  # MySQL 终态提交后再清理。

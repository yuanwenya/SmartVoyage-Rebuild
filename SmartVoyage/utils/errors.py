"""数据库、MCP 和 A2A 共用的公开错误字段，不传递异常原文和连接信息。"""


def failure(code, message, source, *, retryable=False, correctable=False):
    # retryable 表示稍后可重试；correctable 表示本轮可以让模型修正工具参数。
    return dict(status="error", code=code, message=message, source=source,
                retryable=retryable, correctable=correctable)


def database_error(errno):
    if errno in (2002, 2003, 2006, 2013):
        error = failure("DATABASE_UNAVAILABLE", "数据库服务暂时不可用，请稍后重试。", "mysql", retryable=True)
    elif errno == 1045:
        error = failure("DATABASE_AUTH_FAILED", "数据库认证失败，请联系管理员检查配置。", "mysql")
    elif errno in (1049, 1146):
        error = failure("DATABASE_SCHEMA_ERROR", "数据库或数据表不存在，请检查初始化状态。", "mysql")
    else:
        error = failure("DATABASE_QUERY_FAILED", "数据库查询执行失败，请检查服务日志。", "mysql")
    error["errno"] = errno
    return error


def publish_error(task, error, text, source):
    # 只公开约定字段，不复制子任务的其他元数据或原始数据库响应。
    info = failure("AGENT_FAILED", text, source)
    for key in (*info, "errno"):
        if key in error:
            info[key] = error[key]
    task.metadata["error"] = info

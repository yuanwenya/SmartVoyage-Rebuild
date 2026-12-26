"""登录令牌只在签发时返回，Redis 键保存其摘要。"""
import hashlib
import secrets
from uuid import uuid4
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from mysql.connector import IntegrityError
from SmartVoyage.api.schemas import Credentials
from SmartVoyage.services.storage import cache, transaction

router = APIRouter(prefix="/auth", tags=["身份"])
bearer = HTTPBearer(auto_error=False)  # 从 Authorization 读取 Bearer 令牌。
hasher = PasswordHasher()  # 库负责生成独立盐和编码参数。
dummy = hasher.hash(secrets.token_urlsafe(32))  # 未注册的用户名也执行一次验证。
TTL = 3600  # 令牌固定一小时有效。


def limit(scope, maximum):
    # 同一事务中计数并只给新键设过期时间，避免并发漏设 TTL。
    with cache.pipeline() as pipe:
        key = "sv:limit:" + scope  # 注册、登录、提交和新建会话分开计数。
        count, _ = pipe.incr(key).expire(key, 60, nx=True).execute()  # INCR 返回新计数，NX 保持原窗口截止时间。
    if count > maximum:
        raise HTTPException(429, "请求过于频繁，请稍后重试")


def token_key(token):
    return "sv:login:" + hashlib.sha256(token.encode()).hexdigest()  # 使用随机令牌的摘要作为 Redis 键名。


def identity(credentials: HTTPAuthorizationCredentials = Depends(bearer)):
    key = token_key(credentials.credentials) if credentials else None  # 无凭据时不查询 Redis。
    uid = cache.get(key) if key else None  # 过期、注销或不存在时都拒绝。
    if not uid:
        raise HTTPException(401, "请重新登录", headers={"WWW-Authenticate": "Bearer"})
    return uid  # 下游接口只接收服务器查到的用户号。


@router.post("/register", status_code=201)
def register(body: Credentials, request: Request):
    limit("register:" + request.client.host, 10)  # 注册按来源 IP 限制。
    uid = str(uuid4())  # 用户号由服务器生成。
    encoded = hasher.hash(body.password.get_secret_value())  # 只把 Argon2 哈希写入数据库。
    try:
        with transaction() as cur:
            cur.execute("INSERT INTO sv_users(id,username,password_hash) VALUES(%s,%s,%s)",
                        (uid, body.username.lower(), encoded))  # 用户名忽略大小写，密码保留原始字符。
    except IntegrityError as exc:
        if exc.errno == 1062:  # 1062 表示唯一约束冲突。
            raise HTTPException(409, "用户名已存在") from None
        raise
    return {"user_id": uid}


@router.post("/login")
def login(body: Credentials, request: Request, response: Response):
    limit("login:" + request.client.host, 20)  # 在耗时的密码校验之前计数。
    with transaction() as cur:
        cur.execute("SELECT id,password_hash FROM sv_users WHERE username=%s", (body.username.lower(),))  # 密码比较交给 Argon2。
        row = cur.fetchone()
    try:
        hasher.verify(row["password_hash"] if row else dummy, body.password.get_secret_value())  # 即使用户不存在，也执行一次哈希验证。
    except VerifyMismatchError:
        row = None
    if not row:
        raise HTTPException(401, "用户名或密码错误")  # 两种失败使用同一提示。
    token = secrets.token_urlsafe(32)  # 每次登录创建独立的随机凭据。
    cache.set(token_key(token), row["id"], ex=TTL)  # 令牌摘要映射到用户，过期自动删除。
    response.headers["Cache-Control"] = "no-store"  # 避免缓存登录响应。
    return {"access_token": token, "token_type": "bearer", "expires_in": TTL}


@router.post("/logout", status_code=204)
def logout(uid: str = Depends(identity), credentials: HTTPAuthorizationCredentials = Depends(bearer)):
    cache.delete(token_key(credentials.credentials))  # 只注销当前设备，不删除 MySQL 历史。
    return Response(status_code=204)  # 204 表示成功且没有响应正文。

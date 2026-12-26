# configparser 读取 INI，os 查询进程环境变量，Path 负责拼接文件路径。
import configparser
import os
from pathlib import Path

# 安装的包名是 python-dotenv，导入时使用 dotenv。
from dotenv import load_dotenv

# 从当前文件定位 SmartVoyage 目录，换一个工作目录启动也能找到配置文件。
PROJECT_ROOT = Path(__file__).resolve().parent
# 首次导入模块时加载 .env。默认保留进程里已经设置的同名变量。
load_dotenv(PROJECT_ROOT / ".env")
# 这里只构造默认路径，实例化 Config 时才读取 INI 内容。
CONFIG_FILE = PROJECT_ROOT / "config.ini"


class Config:
    # 调用 Config() 使用默认路径，也可以传入其他 INI 文件用于测试。
    def __init__(self, config_file=CONFIG_FILE):
        # 关闭插值，让配置值中的百分号按原字符读取。
        self.config = configparser.ConfigParser(interpolation=None)
        # 每个实例各读一次 INI。文件缺失时，后续查询仍可使用备用值。
        self.config.read(config_file, encoding="utf-8")

        # 模型客户端从这里取得接口地址。环境变量缺失时依次采用 INI 和代码默认值。
        self.base_url = os.getenv("LLM_BASE_URL", self._get("llm", "base_url", "https://api.deepseek.com"))
        # 优先使用环境中的密钥。两个来源都缺失时，_get 默认返回空字符串。
        self.api_key = os.getenv("LLM_API_KEY", self._get("llm", "api_key"))
        # 先计算 _get 的备用值，再调用 getenv。只要存在 LLM_MODEL，就采用环境里的值。
        self.model_name = os.getenv("LLM_MODEL", self._get("llm", "model", "deepseek-chat"))
        # 温度只查 INI。读取结果是字符串，需要转换为浮点数。
        self.temperature = float(self._get("llm", "temperature", "0.1"))

        # MySQL 连接地址。Python 在本机运行时默认连接 localhost。
        self.host = os.getenv("MYSQL_HOST", self._get("mysql", "host", "localhost"))
        # 主机连接容器时模板指定 3309；两处都未配置时用 3306。空串或非数字会触发 ValueError。
        self.port = int(os.getenv("MYSQL_PORT", self._get("mysql", "port", "3306")))
        # 数据库登录用户名，来自 MYSQL_USER 或 INI 的 [mysql] 段。
        self.user = os.getenv("MYSQL_USER", self._get("mysql", "user", "root"))
        # 数据库连接使用此密码，调试时避免打印它。
        self.password = os.getenv("MYSQL_PASSWORD", self._get("mysql", "password"))
        # 连接后选用的数据库，默认是存放天气和票务表的 travel_rag。
        self.database = os.getenv("MYSQL_DATABASE", self._get("mysql", "database", "travel_rag"))
        # 原有环境变量优先，INI 中的相对路径从包目录解析。
        default_log = self._get("logger", "log_file", "logs/app.log")
        self.log_file = os.getenv("LOG_FILE") or str(PROJECT_ROOT / default_log)

        # 密钥只从环境读取，禁止写到公共模板或输出到日志。
        self.qweather_api_key = os.getenv("QWEATHER_API_KEY", "").strip()
        # 只读取域名，请求时再检查域名后缀并拼接固定路径。
        self.qweather_api_host = (
            os.getenv("QWEATHER_API_HOST") or self._get("weather", "api_host")
        ).strip().lower()
        # 保留原项目的兼容字段，实际查票地址由实时票务模块管理。
        self.url_123 = ""
        # 将意图映射到 Agent 名称。航班、火车和演出共用票务 Agent，实际请求由主控发送。
        self.intent = {
            "weather": "WeatherQueryAssistant",
            "flight": "TicketQueryAssistant",
            "train": "TicketQueryAssistant",
            "concert": "TicketQueryAssistant",
            "order": "TicketOrderAssistant",
        }

    # 例如 _get("llm", "model", "deepseek-chat") 查询 [llm] 下的 model。
    def _get(self, section, key, fallback=""):
        # 找不到配置段或键时返回 fallback，已有键的空值会被保留。
        return self.config.get(section, key, fallback=fallback)

    # 保留旧调用方式。当前 env 参数不参与环境切换。
    def get_mysql_config(self, env="test"):
        # 按主机、用户、密码、库名的顺序返回四项，连接端口另取 self.port。
        return self.host, self.user, self.password, self.database


# 直接运行模块时执行以下自检；其他模块导入 Config 时跳过。
if __name__ == "__main__":
    conf = Config()
    # 只打印模型名、库名和端口，方便核对配置来源。
    print(conf.model_name, conf.database, conf.port)

# backend/core/exceptions.py
# EcomAgent 统一异常体系：所有自定义异常都继承同一个基类，
# 便于「一次捕获全部」以及按「可重试 / 不可重试」分类处理。

# 自定义异常  Exception 通用异常类
class EcomAgentBaseError(Exception):

    """所有 EduAgent 自定义异常的基类（继承 Python 内置的 Exception）。
    比普通异常多带两样上下文：是哪个 Agent 出的错、以及任意细节字典。"""
    def __init__(self, message: str, agent_type: str = "", details: dict = None):
        # message：错误描述文字；agent_type：哪个 Agent（qa/exam/...）；details：额外细节
        super().__init__(message)          # 调用父类 Exception 的初始化，把错误消息存好
        self.agent_type = agent_type       # 记录出错的 Agent 类型，方便日志与排查
        self.details = details or {}       # 记录细节字典；传 None 时用空字典 {} 兜底，避免后续访问报错


class LLMAPIError(EcomAgentBaseError):
    """大模型 API 调用失败（超时 / 限流 / 网络错误）。属于【可重试】异常。"""
    pass                                   # 无需额外逻辑，直接继承基类的能力即可


class AgentExecutionError(EcomAgentBaseError):
    """Agent 业务逻辑执行失败。"""
    pass


class PipelineError(EcomAgentBaseError):
    """多 Agent Pipeline（流水线编排）失败。"""
    pass


class IntentRouteError(EcomAgentBaseError):
    """意图识别路由失败（没判断出该交给哪个 Agent）。"""
    pass


class MilvusConnectionError(EcomAgentBaseError):
    """Milvus 向量库连接失败。属于【可重试】异常。"""
    pass


class FileParseError(EcomAgentBaseError):
    """文件解析失败（Word / PDF）。"""
    pass


class InvalidInputError(EcomAgentBaseError):
    """用户输入不合法。属于【不可重试】异常（重试也不会变合法）。"""
    pass


class AuthenticationError(EcomAgentBaseError):
    """认证失败。属于【不可重试】异常。"""
    pass


if __name__ == '__main__':
    # qa 发现begm3 oom
    try:
        # raise 异常对象
        raise  MilvusConnectionError("OOM",agent_type="qa",details={"model":"bgem3"})
    except Exception as e:
        print(f"捕获的到的异常为 {e} | agent_type={e.agent_type} | details={e.details}")

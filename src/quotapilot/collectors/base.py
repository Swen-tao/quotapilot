from abc import ABC, abstractmethod

REGISTRY = {}


class Collector(ABC):
    """返回以来源内部池名为键的观测字典，调用方逐池归一化。"""

    def __init_subclass__(cls, *, kind):
        super().__init_subclass__()
        REGISTRY[kind] = cls

    def __init__(self, config, root, now):
        self.config = config
        self.root = root
        self.now = now
        self.timeout = float(config.get("timeout", 8))
        if not 0 < self.timeout <= 60:
            raise ValueError("invalid timeout")

    @abstractmethod
    def collect(self):
        raise NotImplementedError

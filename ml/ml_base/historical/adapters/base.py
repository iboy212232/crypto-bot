"""Base adapter interface for historical data sources."""

from abc import ABC, abstractmethod
from . import source_status as ss


class BaseAdapter(ABC):
    def __init__(self, data_dir=None):
        self.data_dir = data_dir

    @abstractmethod
    def describe(self):
        pass

    @abstractmethod
    def check_access(self):
        pass

    @abstractmethod
    def plan(self, request):
        pass

    def iter_partitions(self, plan):
        return iter(plan.get("partitions", []))

    def fetch_partition(self, partition, request):
        raise NotImplementedError

    def parse_partition(self, raw, partition):
        raise NotImplementedError

    def close(self):
        pass

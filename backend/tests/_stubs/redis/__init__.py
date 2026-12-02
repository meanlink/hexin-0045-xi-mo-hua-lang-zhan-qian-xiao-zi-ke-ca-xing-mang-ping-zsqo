class _Redis:
    def __init__(self, *args, **kwargs):
        self.store = {}

    def ping(self):
        return True

    def set(self, key, value, ex=None):
        self.store[key] = value
        return True

    def get(self, key):
        return self.store.get(key)

    def exists(self, key):
        return 1 if key in self.store else 0


class Redis:
    def __init__(self, *args, **kwargs):
        self._client = _Redis(*args, **kwargs)

    @staticmethod
    def from_url(url, *args, **kwargs):
        return _Redis()


def from_url(url, *args, **kwargs):
    return _Redis()

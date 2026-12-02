class Composed:
    def __init__(self, parts):
        self.parts = parts


class SQL:
    def __init__(self, text):
        self.text = text

    @staticmethod
    def SQL(text):
        return SQL(text)

    def format(self, *args, **kwargs):
        return Composed([self.text])


def Identifier(name):
    return SQL(name)

class _DbError(Exception):
    pass


class UniqueViolation(_DbError):
    pass


class ForeignKeyViolation(_DbError):
    pass


class OperationalError(_DbError):
    pass

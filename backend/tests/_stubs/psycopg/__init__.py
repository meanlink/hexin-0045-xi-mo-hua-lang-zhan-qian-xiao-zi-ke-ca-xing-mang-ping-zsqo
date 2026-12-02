"""Test-only psycopg stub backed by an in-memory relational store.

The real psycopg package is installed in production; this package only shadows it
on sys.path while the test suite runs, so application code stays untouched.
"""
from .fake import connect, reset_store

__all__ = ["connect", "reset_store"]

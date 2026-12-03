"""Shared test infrastructure.

Contains test-only helpers that several test packages need: controlled
dependency doubles and the registry-driven fault-injection seam described by
Fault injection remains test-only. Nothing here is imported by ``src/`` — it exists to make
failure behaviour expressible in tests without patching the code under test.
"""

#!/usr/bin/env python3
"""Ephemeral GIT_ASKPASS helper that reads GITHUB_TOKEN from environment only."""
import os
import sys

prompt = " ".join(sys.argv[1:]).lower()
if "username" in prompt:
    print("x-access-token")
else:
    print(os.environ.get("GITHUB_TOKEN", ""))

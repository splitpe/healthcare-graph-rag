#!/bin/bash
cd /home/labuser/github/casestudy2
exec python3 -m uvicorn src.api.main:app --port 8000 --workers ${WORKERS:-1} > /tmp/api.log 2>&1

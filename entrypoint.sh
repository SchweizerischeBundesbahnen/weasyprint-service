#!/bin/bash

BUILD_TIMESTAMP="$(cat /opt/weasyprint/.build_timestamp)"
export WEASYPRINT_SERVICE_BUILD_TIMESTAMP=${BUILD_TIMESTAMP}

# Update font cache to include any custom mounted fonts
fc-cache -f

# python is the one of the venv, first in PATH. exec replaces this shell with it, so "docker stop"
# delivers SIGTERM to Python itself: uvicorn stops accepting requests and runs the shutdown hooks
# which close the metrics server.
exec python -m app.weasyprint_service_application

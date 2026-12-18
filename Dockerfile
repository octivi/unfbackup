# SPDX-FileCopyrightText: 2026  IMAGIN sp. z o.o.
# SPDX-FileContributor: Marcin Engelmann <mengelmann@octivi.com>
# SPDX-License-Identifier: MIT
#
# Part of the unfbackup UniFi OS controller backup project (https://github.com/octivi/unfbackup)
# Maintained by Octivi's DevOps team (https://octivi.com/devops)
#
# https://docs.docker.com/reference/dockerfile/

FROM python:3.15.3-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d

ARG UNFBACKUP_UID=10001
ARG UNFBACKUP_GID=10001

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /opt/unfbackup

RUN groupadd --gid "${UNFBACKUP_GID}" unfbackup \
    && useradd --uid "${UNFBACKUP_UID}" --gid "${UNFBACKUP_GID}" --home-dir /nonexistent --shell /usr/sbin/nologin unfbackup \
    && mkdir -p /backup \
    && chown unfbackup:unfbackup /backup

COPY --chmod=0644 requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chmod=0755 unfbackup.py .

USER ${UNFBACKUP_UID}:${UNFBACKUP_GID}

ENV UNFBACKUP_DEST_DIR=/backup

CMD ["python", "/opt/unfbackup/unfbackup.py"]

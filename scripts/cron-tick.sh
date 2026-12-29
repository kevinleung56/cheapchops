#!/bin/sh
# Fast cron entrypoint for `cheapchop ingest tick --source all`.
#
# Starting the Python CLI costs several seconds on the micro VM. Most 5-minute
# ticks have nothing due, so check source_schedules directly in Postgres and
# only launch the full CLI when a scheduled source actually needs work.
set -eu
cd /opt/cheapchops

DUE=$(/usr/bin/docker exec cheapchop-db-1 psql -U cheapchop -d cheapchop -Atc "
WITH expected(source_id) AS (VALUES ('aldi'), ('igashop'), ('manual'))
SELECT EXISTS (
  SELECT 1
  FROM expected e
  LEFT JOIN source_schedules s USING (source_id)
  WHERE s.source_id IS NULL
     OR (
       (s.cooldown_until IS NULL OR s.cooldown_until <= now())
       AND (s.next_attempt_at IS NULL OR s.next_attempt_at <= now())
     )
);" 2>/dev/null || echo t)

if [ "$DUE" = "t" ]; then
  exec /usr/bin/docker compose -f docker-compose.prod.yml exec -T api \
    nice -n 19 cheapchop ingest tick --source all
fi

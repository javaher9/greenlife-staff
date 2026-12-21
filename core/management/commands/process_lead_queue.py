import logging
import time
from threading import Thread

from django.core.management.base import BaseCommand
from django.db import close_old_connections, connections

from core.lead_routing import release_pending_leads_if_ready

logger = logging.getLogger(__name__)


def _observe_queues():
    # A separate thread and connection isolate both slow SQL and transient
    # errors from the existing 15-second lead distributor.
    try:
        from core.agent_scan import scan_opportunities
        scan_opportunities()
    except Exception as exc:
        logger.warning('Agent scan failed (%s); retry next cycle', type(exc).__name__)
    # Independent of the queue transaction and of the 15-second distributor.
    # This observer already owns its own connection and wakes every 5 minutes.
    try:
        from core.daybook import capture_night
        capture_night()
    except Exception as exc:
        logger.warning('Nightly digest deferred (%s)', type(exc).__name__)
    finally:
        connections.close_all()


class Command(BaseCommand):
    help = 'Distribute pending call-center leads independently of SMS/network latency.'

    def add_arguments(self, parser):
        parser.add_argument('--loop', action='store_true')
        parser.add_argument('--interval', type=int, default=15)

    def handle(self, *args, **options):
        next_scan = 0
        observer = None
        while True:
            close_old_connections()
            try:
                count = release_pending_leads_if_ready()
                if count:
                    self.stdout.write(f'Pending leads assigned: {count}')
            except Exception:
                if not options['loop']:
                    raise
                logger.exception('Lead routing failed; retry on next tick')
            finally:
                close_old_connections()
            if not options['loop']:
                return
            if time.monotonic() >= next_scan:
                next_scan = time.monotonic() + 300
                try:
                    if observer is None or not observer.is_alive():
                        observer = Thread(target=_observe_queues, name='lead-observer', daemon=True)
                        observer.start()
                except Exception as exc:
                    logger.warning('Agent scan unavailable (%s); retry next cycle', type(exc).__name__)
            time.sleep(max(5, min(options['interval'], 60)))

import hashlib
import ipaddress
import logging
from functools import lru_cache
from pathlib import Path

import geoip2.database
from geoip2.errors import AddressNotFoundError, GeoIP2Error
from django.conf import settings
from django.core.cache import caches
from user_agents import parse


logger = logging.getLogger(__name__)
LOCATION_CACHE_SECONDS = 30 * 24 * 60 * 60
EMPTY_LOCATION_CACHE_SECONDS = 6 * 60 * 60


@lru_cache(maxsize=2)
def _geoip_reader(database_path):
    return geoip2.database.Reader(database_path)


def parse_user_agent(user_agent):
    parsed = parse(user_agent or '')
    device = parsed.device
    if parsed.is_tablet:
        device_type = 'tablet'
    elif parsed.is_mobile:
        device_type = 'mobile'
    elif any(word in device.family.lower() for word in ('laptop', 'notebook')):
        device_type = 'laptop'
    elif parsed.is_pc:
        device_type = 'desktop'
    else:
        device_type = 'unknown'

    browser_family = parsed.browser.family.lower()
    if browser_family.startswith(('chrome', 'chromium')):
        browser = 'Chrome'
    elif browser_family.startswith('firefox'):
        browser = 'Firefox'
    elif browser_family.startswith(('edge', 'microsoft edge')):
        browser = 'Edge'
    elif 'safari' in browser_family:
        browser = 'Safari'
    elif browser_family.startswith('opera'):
        browser = 'Opera'
    else:
        browser = 'Other'

    os_family = parsed.os.family.lower()
    if os_family.startswith('windows'):
        operating_system = 'Windows'
    elif os_family.startswith('android'):
        operating_system = 'Android'
    elif os_family.startswith(('ios', 'iphone', 'ipad')):
        operating_system = 'iOS'
    elif os_family.startswith(('mac os', 'macos')):
        operating_system = 'macOS'
    elif os_family.startswith('linux'):
        operating_system = 'Linux'
    else:
        operating_system = 'Other'

    return {
        'device_type': device_type,
        'browser': browser,
        'browser_version': parsed.browser.version_string[:40],
        'operating_system': operating_system,
        'operating_system_version': parsed.os.version_string[:40],
    }


def _lookup_geoip(ip_address):
    location = {'country': '', 'region': '', 'city': '', 'isp': ''}
    city_database = getattr(settings, 'GEOIP_CITY_DB', '')
    isp_database = getattr(settings, 'GEOIP_ISP_DB', '')

    if city_database and Path(city_database).is_file():
        try:
            record = _geoip_reader(str(Path(city_database).resolve())).city(ip_address)
            location.update({
                'country': record.country.name or '',
                'region': record.subdivisions.most_specific.name or '',
                'city': record.city.name or '',
            })
        except AddressNotFoundError:
            pass
        except (GeoIP2Error, OSError, ValueError):
            logger.warning('Visitor city lookup failed; check the configured GeoIP database.')

    if isp_database and Path(isp_database).is_file():
        try:
            record = _geoip_reader(str(Path(isp_database).resolve())).isp(ip_address)
            location['isp'] = record.isp or ''
        except AddressNotFoundError:
            pass
        except (GeoIP2Error, OSError, ValueError):
            logger.warning('Visitor ISP lookup failed; check the configured GeoIP database.')

    return location


def get_ip_location(ip_address):
    try:
        parsed_ip = ipaddress.ip_address(ip_address)
    except (TypeError, ValueError):
        return {'country': '', 'region': '', 'city': '', 'isp': ''}

    if not parsed_ip.is_global:
        return {'country': '', 'region': '', 'city': '', 'isp': ''}

    cache_key = 'visitor-location:' + hashlib.sha256(
        str(parsed_ip).encode('ascii'),
    ).hexdigest()
    location_cache = caches[settings.VISITOR_LOCATION_CACHE_ALIAS]
    cached_location = location_cache.get(cache_key)
    if cached_location is not None:
        return cached_location

    from .models import DailyVisitor

    previous_location = (
        DailyVisitor.objects.filter(ip_address=str(parsed_ip))
        .exclude(country='', region='', city='', isp='')
        .order_by('-date')
        .values('country', 'region', 'city', 'isp')
        .first()
    )
    location = previous_location or _lookup_geoip(str(parsed_ip))
    location_cache.set(
        cache_key,
        location,
        LOCATION_CACHE_SECONDS if any(location.values()) else EMPTY_LOCATION_CACHE_SECONDS,
    )
    return location

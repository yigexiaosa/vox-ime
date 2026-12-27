from cheroot.wsgi import Server
from wsgidav.wsgidav_app import WsgiDAVApp

from .config import HubSettings


def create_server(config):
    if not config.webdav_password or not config.webdav_user:
        raise RuntimeError('WebDAV requires credentials')
    app = WsgiDAVApp({
        'provider_mapping': {'/': str(config.prepare_webdav())},
        'http_authenticator': {'accept_basic': True, 'accept_digest': False, 'default_to_digest': False},
        'simple_dc': {'user_mapping': {'*': {config.webdav_user: {'password': config.webdav_password}}}},
        'verbose': 1,
    })
    return Server((config.webdav_host, config.webdav_port), app, numthreads=4)


if __name__ == '__main__':
    create_server(HubSettings()).start()

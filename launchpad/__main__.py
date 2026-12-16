import logging

import uvicorn
from neuro_logging import init_logging

from launchpad.app_factory import create_app
from launchpad.auth.login_monitor import redact_auth_query
from launchpad.config import EnvironConfigFactory


if __name__ == "__main__":
    # local run
    init_logging(health_check_url_path="/ping")
    logging.getLogger("uvicorn.access").addFilter(redact_auth_query)
    config = EnvironConfigFactory().create()
    uvicorn.run(
        create_app(config=config),
        port=config.server.port,
        host=config.server.host,
        proxy_headers=True,
        forwarded_allow_ips="*",
        log_config=None,
    )

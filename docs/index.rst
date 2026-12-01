Turnix backend
==============

Turnix serves BOE natural gas tariffs and their fiscal breakdown through its HTTP
API. The public SPA uses the web adapter to reach the same authenticated API.

Application
-----------

.. autofunction:: turnix.app.create_app

Configuration
-------------

.. autoclass:: turnix.config.Settings

Public SPA adapter
------------------

.. autofunction:: turnix.spa.install_spa

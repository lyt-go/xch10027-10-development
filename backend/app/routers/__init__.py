"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。

注意注册顺序：analysis / stats / receipt 含有 ``/api/<固定前缀>/<固定动作>`` 这类
两段及以上的固定路径，必须先于 resource 的动态路由 ``GET /api/{module}/{entry_id}``
注册，否则第二段（如 dashboard、batches）会被当作 entry_id 做整数校验而返回 422。
"""
from app.routers import receipt, analysis, stats, resource

ROUTERS = [receipt, analysis, stats, resource]

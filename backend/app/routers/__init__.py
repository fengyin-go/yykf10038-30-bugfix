"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from app.routers import cross, funding_review, resource

# cross / funding_review 含固定前缀路径，必须在 resource 的动态路由 /{module} 之前注册，
# 否则 /api/cross/* 与 /api/funding/slips 等会被动态路径抢先匹配。
ROUTERS = [cross, funding_review, resource]

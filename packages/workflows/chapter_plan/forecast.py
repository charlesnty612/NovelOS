"""写前叙事预报（Wave 4 / A1，2026-11-25）——**门面**。

实现落在 ``packages/domain/chapter/forecast.py``：``packages/core/api`` 的路由层
必须能 import 它，而 AGENTS 硬规则禁止 ``packages/core/`` 出现
``packages.workflows`` 字面量（``tests/unit/test_no_core_to_workflows_dep.py`` 看守）。
本模块只做再导出，供 ``packages/workflows/`` 内的编排代码按方案落点引用。
"""

from packages.domain.chapter.forecast import (  # noqa: F401
    FORECAST_AGENT,
    FORECAST_BRANCH_DEFAULT,
    FORECAST_BRANCH_MAX,
    FORECAST_BRANCH_MIN,
    ForecastNotFound,
    StaleForecastError,
    generate_forecast,
    get_forecast,
    list_forecasts,
    select_branch,
)

__all__ = [
    "FORECAST_AGENT",
    "FORECAST_BRANCH_DEFAULT",
    "FORECAST_BRANCH_MAX",
    "FORECAST_BRANCH_MIN",
    "ForecastNotFound",
    "StaleForecastError",
    "generate_forecast",
    "get_forecast",
    "list_forecasts",
    "select_branch",
]

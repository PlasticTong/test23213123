# -*- coding: utf-8 -*-
"""
Tencent is pleased to support the open source community by making 蓝鲸智云PaaS平台社区版 (BlueKing PaaS Community
Edition) available.
Copyright (C) 2017-2021 THL A29 Limited, a Tencent company. All rights reserved.
Licensed under the MIT License (the "License"); you may not use this file except in compliance with the License.
You may obtain a copy of the License at
http://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing, software distributed under the License is distributed on
    an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the License for the
specific language governing permissions and limitations under the License.
"""

import json
import os
from typing import Any

import requests
from django.conf import settings
from django.http import HttpRequest

from blueapps.core.exceptions import ApiNetworkError, ApiResultError, ParamValidationError
from blueapps.utils.logger import logger

CMDB_GATEWAY_NAME = "bk-cmdb"
CMDB_SEARCH_BUSINESS_PATH = "/api/v3/open/biz/search/0"
# 社区版 bk-cmdb 仅发布 prod stage
CMDB_API_STAGE = "prod"
DEFAULT_PAGE_START = 0
DEFAULT_PAGE_LIMIT = 20
MAX_PAGE_LIMIT = 200
REQUEST_TIMEOUT_SECONDS = 15
DEFAULT_TENANT_ID = "system"


def parse_page_params(start_raw: str | None, limit_raw: str | None) -> tuple[int, int]:
    """
    解析分页参数。

    :param start_raw: 起始位置原始字符串
    :param limit_raw: 每页条数原始字符串
    :return: (start, limit)
    """
    try:
        start = DEFAULT_PAGE_START if start_raw in (None, "") else int(start_raw)
        limit = DEFAULT_PAGE_LIMIT if limit_raw in (None, "") else int(limit_raw)
    except (TypeError, ValueError) as exc:
        raise ParamValidationError("start 和 limit 必须是整数") from exc

    if start < 0:
        raise ParamValidationError("start 必须是大于等于 0 的整数")
    if limit <= 0 or limit > MAX_PAGE_LIMIT:
        raise ParamValidationError(f"limit 必须是 1 到 {MAX_PAGE_LIMIT} 之间的整数")
    return (start, limit)


def _resolve_tenant_id(request: HttpRequest) -> str:
    """解析当前请求的租户 ID。"""
    tenant_id = os.getenv("BKPAAS_APP_TENANT_ID", "").strip()
    if tenant_id:
        return tenant_id
    user_tenant_id = getattr(getattr(request, "user", None), "tenant_id", "") or ""
    if user_tenant_id:
        return str(user_tenant_id)
    return DEFAULT_TENANT_ID


def _build_auth_headers(request: HttpRequest) -> dict[str, str]:
    """构造多租户 APIGW 请求头。"""
    auth_payload: dict[str, str] = {
        "bk_app_code": settings.APP_CODE,
        "bk_app_secret": settings.SECRET_KEY,
    }
    bk_token = request.COOKIES.get("bk_token", "")
    if bk_token:
        auth_payload["bk_token"] = bk_token
    return {
        "Content-Type": "application/json",
        "X-Bkapi-Authorization": json.dumps(auth_payload),
        "X-Bk-Tenant-Id": _resolve_tenant_id(request),
    }


def call_cmdb_apigw(
    request: HttpRequest,
    resource_path: str,
    json_body: dict[str, Any],
) -> dict[str, Any]:
    """
    调用社区版多租户 bk-cmdb 网关。

    :param request: 当前请求
    :param resource_path: 网关资源路径
    :param json_body: JSON 请求体
    :return: 网关响应
    """
    tmpl = (getattr(settings, "BK_API_URL_TMPL", "") or os.getenv("BK_API_URL_TMPL", "")).rstrip("/")
    if not tmpl:
        raise ApiResultError("缺少 BK_API_URL_TMPL 配置，无法请求蓝鲸网关")
    if not settings.APP_CODE or not settings.SECRET_KEY:
        raise ApiResultError("缺少 APP_CODE 或 SECRET_KEY，无法请求蓝鲸网关")

    url = f"{tmpl.format(api_name=CMDB_GATEWAY_NAME)}/{CMDB_API_STAGE}{resource_path}"
    try:
        response = requests.post(
            url=url,
            headers=_build_auth_headers(request),
            json=json_body,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        logger.error("请求网关 %s%s 网络异常: %s", CMDB_GATEWAY_NAME, resource_path, exc)
        raise ApiNetworkError(f"请求网关 {CMDB_GATEWAY_NAME}{resource_path} 网络异常: {exc}") from exc

    try:
        payload = response.json()
    except ValueError as exc:
        logger.error("网关 %s%s 返回非 JSON，HTTP %s", CMDB_GATEWAY_NAME, resource_path, response.status_code)
        raise ApiResultError(f"网关返回非 JSON（HTTP {response.status_code}）") from exc

    if response.status_code >= 400 or payload.get("result") is False:
        err_obj = payload.get("error")
        err_message = err_obj.get("message") if isinstance(err_obj, dict) else payload.get("message")
        raise ApiResultError(err_message or f"网关调用失败（HTTP {response.status_code}）")
    return payload


def _match_keyword(biz: dict[str, Any], keyword: str) -> bool:
    """判断业务是否匹配搜索关键字。"""
    biz_id = str(biz.get("bk_biz_id", ""))
    biz_name = str(biz.get("bk_biz_name", ""))
    keyword_lower = keyword.lower()
    return keyword_lower in biz_id.lower() or keyword_lower in biz_name.lower()


def search_business(request: HttpRequest, keyword: str, start: int, limit: int) -> dict[str, Any]:
    """
    查询 CMDB 业务列表，并按关键字过滤业务 ID / 业务名。

    :param request: 当前请求
    :param keyword: 搜索关键字
    :param start: 起始位置
    :param limit: 每页条数
    :return: 含 count 与 info 的结果
    """
    fields = [
        "bk_biz_id",
        "bk_biz_name",
        "bk_biz_maintainer",
        "operator",
        "create_time",
        "last_time",
    ]
    if keyword:
        payload = call_cmdb_apigw(
            request,
            CMDB_SEARCH_BUSINESS_PATH,
            {
                "fields": fields,
                "page": {"start": 0, "limit": MAX_PAGE_LIMIT, "sort": "bk_biz_id"},
            },
        )
        data = payload.get("data") or {}
        info = data.get("info") or []
        matched = [item for item in info if _match_keyword(item, keyword)]
        page_info = matched[start : start + limit]
        return {"count": len(matched), "info": page_info}

    payload = call_cmdb_apigw(
        request,
        CMDB_SEARCH_BUSINESS_PATH,
        {
            "fields": fields,
            "page": {"start": start, "limit": limit, "sort": "bk_biz_id"},
        },
    )
    data = payload.get("data") or {}
    return {
        "count": data.get("count") or 0,
        "info": data.get("info") or [],
    }

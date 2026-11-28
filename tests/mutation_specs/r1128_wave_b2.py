"""2026-11-28 全仓审查 Wave B 第二批（F5/F6/F7/F8）的突变规格。

每条钉一个**失效方向**（撤掉修复即应红）：

* F5-M1 ``_paragraphs`` 空文本返回 ``[""]`` ⇒ ``base_degraded`` 恒假
  ⇒ ``test_three_way_empty_base_reports_degraded_without_leading_blank`` 必红；
* F6-M1 撤掉 pending 状态守卫 ⇒ applied 提案可被驳回
  ⇒ ``test_reject_applied_proposal_is_conflict_and_audit_unchanged`` 必红；
* F6-M2 路由把冲突映射成 400 ⇒ API 测的 409 断言必红；
* F7-M1 ProviderError 映射退出 502 ⇒ 预报 API 的状态码断言必红（裸 500/异常）；
* F8-M1 撤掉「损坏 manifest 且无匹配 ⇒ 拒绝」⇒ 内容仓会分叉
  ⇒ ``test_corrupt_manifest_without_match_refuses_to_create`` 必红；
* F8-M2 把拒绝条件放宽成「只要见到损坏就拒」⇒ 健康目录也无法复用
  ⇒ ``test_healthy_dir_wins_over_corrupt_sibling`` 必红。

F5/F8 是「静默错」类缺陷（不报错但语义错），故 M1 类突变必须靠**内容/目录**
断言捕获，而不是退出码。
"""

MUTATIONS = [
    (
        "F5-M1",
        "packages/domain/chapter/proposals.py",
        "    if not text or not text.strip():\n        return []\n",
        "    if False:  # MUTATION-F5-M1: 空文本仍返回 ['']\n        return []\n",
        "tests/unit/test_draft_proposals.py",
    ),
    (
        "F6-M1",
        "packages/domain/chapter/proposals.py",
        '        if row["status"] != STATUS_PENDING:\n            raise ProposalConflictError(\n'
        '                {\n                    "code": "proposal_not_pending",\n'
        '                    "proposal_id": proposal_id,\n                    "status": row["status"],\n'
        '                    "hint": "只能驳回 pending 状态的提案",\n',
        "        if False:  # MUTATION-F6-M1: 撤掉 pending 守卫\n            raise ProposalConflictError(\n"
        '                {\n                    "code": "proposal_not_pending",\n'
        '                    "proposal_id": proposal_id,\n                    "status": row["status"],\n'
        '                    "hint": "只能驳回 pending 状态的提案",\n',
        "tests/unit/test_draft_proposals.py",
    ),
    (
        "F6-M2",
        "packages/core/api/routers/proposals.py",
        "    try:\n        return reject_proposal(\n            _db(request), proposal_id, rejected_by=body.rejected_by\n        )\n"
        "    except ProposalNotFound as exc:\n        raise HTTPException(status_code=404, detail=str(exc)) from exc\n"
        "    except ProposalConflictError as exc:\n        raise HTTPException(status_code=409, detail=exc.detail) from exc\n",
        "    try:\n        return reject_proposal(\n            _db(request), proposal_id, rejected_by=body.rejected_by\n        )\n"
        "    except ProposalNotFound as exc:\n        raise HTTPException(status_code=404, detail=str(exc)) from exc\n"
        "    except ProposalConflictError as exc:\n        raise HTTPException(status_code=400, detail=exc.detail) from exc\n",
        "tests/api/test_proposals_api.py",
    ),
    (
        "F7-M1",
        "packages/core/api/routers/forecast.py",
        "    except ProviderError as exc:\n        raise HTTPException(\n            status_code=502,\n",
        "    except ProviderError as exc:\n        raise HTTPException(\n            status_code=500,\n",
        "tests/api/test_forecast_api.py",
    ),
    (
        "F8-M1",
        "packages/core/content_sync/service.py",
        "        if slug is None and corrupt_manifests:\n",
        "        if False and corrupt_manifests:  # MUTATION-F8-M1: 撤掉 fail-closed\n",
        "tests/unit/test_content_sync_corrupt_manifest.py",
    ),
    (
        "F8-M2",
        "packages/core/content_sync/service.py",
        "        if slug is None and corrupt_manifests:\n",
        "        if corrupt_manifests:  # MUTATION-F8-M2: 见过损坏就拒（过度拒绝）\n",
        "tests/unit/test_content_sync_corrupt_manifest.py",
    ),
]

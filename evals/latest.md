# LLM eval results

- Run: https://github.com/VyshnaviMoparthi/claimpilot/actions/runs/50386371665
- Model: google_genai:gemini-3.5-flash-lite
- Claims: 5
- Time (UTC): 2026-12-18T20:59:42Z

## One claim: CLM-000006
```
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/langchain_google_genai/chat_models.py:5671: UserWarning: Model 'gemini-3.5-flash-lite' uses fixed sampling defaults; the sampling parameter(s) temperature will be ignored.
  request = self._build_request_config(

CLM-000006  (google_genai:gemini-3.5-flash-lite)  run b16c80d0-dc7a-4df0-99d8-703b76d49dfb
  "Someone stole my car from the mall parking lot."

INTAKE     use=personal (50%) evidence: no mention
SUPERVISOR round 1: ['coverage', 'fraud'] (llm) - Running initial coverage, fraud, and estimate checks in parallel.  [guardrails: deferred estimate until fraud finishes (needs duplicate flag)]
SUPERVISOR round 2: decide (llm) - Coverage has already found the loss is not covered, so estimate is not needed.
COVERAGE   covered=False Although theft is generally covered under Comprehensive Coverage, the policy explicitly states that we will not pay for a theft loss that was not reported to the police. Since the customer did not file a police report, this exclusion applies and the loss is not covered.
           cites: STANDARD policy > Duties After a Loss (p.2)
FRAUD      risk=high flagged=True This claim was flagged by the fraud scoring tool due to a high-value theft occurring just 6 days after policy inception, combined with a delayed reporting timeline and the absence of a police report. While a new policy alone does not indicate fraud, the lack of a police report for a total vehicle theft warrants a thorough human review.

DECISION   DENY $0  reasons=['THEFT_WITHOUT_POLICE_REPORT']
STATUS     awaiting_approval  -> human review: all denials are reviewed by an adjuster; fraud signals; incident within 30 days of policy start; low confidence on vehicle use (50%)
```

## Golden-set eval
```
_request, http_options, stream=False)
               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/google/genai/_api_client.py", line 2161, in _request
    return retry(self._request_once, http_request, stream)  # type: ignore[no-any-return]
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/tenacity/__init__.py", line 470, in __call__
    do = self.iter(retry_state=retry_state)
         ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/tenacity/__init__.py", line 371, in iter
    result = action(retry_state)
             ^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/tenacity/__init__.py", line 413, in exc_check
    raise retry_exc.reraise()
          ^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/tenacity/__init__.py", line 184, in reraise
    raise self.last_attempt.result()
          ^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/concurrent/futures/_base.py", line 449, in result
    return self.__get_result()
           ^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/concurrent/futures/_base.py", line 401, in __get_result
    raise self._exception
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/tenacity/__init__.py", line 473, in __call__
    result = fn(*args, **kwargs)
             ^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/google/genai/_api_client.py", line 2140, in _request_once
    errors.APIError.raise_for_response(response)
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/google/genai/errors.py", line 187, in raise_for_response
    cls.raise_error(response.status_code, response_json, response)
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/google/genai/errors.py", line 216, in raise_error
    raise ClientError(status_code, response_json, response)
google.genai.errors.ClientError: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. \n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 15, model: gemini-3.5-flash-lite, description: Generate content requests per minute limit exceeded on Free Tier. See https://aistudio.google.com/docs/rate-limits.\nPlease retry in 35.721112337s.', 'status': 'RESOURCE_EXHAUSTED', 'details': [{'@type': 'type.googleapis.com/google.rpc.Help', 'links': [{'description': 'Learn more about Gemini API quotas', 'url': 'https://aistudio.google.com/docs/rate-limits'}]}, {'@type': 'type.googleapis.com/google.rpc.QuotaFailure', 'violations': [{'description': 'Generate content requests per minute limit exceeded on Free Tier. See https://aistudio.google.com/docs/rate-limits.', 'quotaMetric': 'generativelanguage.googleapis.com/generate_content_free_tier_requests', 'quotaId': 'GenerateRequestsPerMinutePerProjectPerModel-FreeTier', 'quotaDimensions': {'model': 'gemini-3.5-flash-lite', 'location': 'global'}, 'quotaValue': '15'}]}, {'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '35s'}]}}

The above exception was the direct cause of the following exception:

Traceback (most recent call last):
  File "/home/runner/work/claimpilot/claimpilot/src/claimpilot/agents/nodes.py", line 66, in wrapper
    out: NodeOut = fn(state)
                   ^^^^^^^^^
  File "/home/runner/work/claimpilot/claimpilot/src/claimpilot/agents/nodes.py", line 200, in coverage
    result, trace = run_tool_agent(get_chat_model("coverage"), COVERAGE_TOOLS, prompts.COVERAGE, user,
                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/home/runner/work/claimpilot/claimpilot/src/claimpilot/agents/tool_loop.py", line 74, in run_tool_agent
    ai: AIMessage = bound.invoke(messages)
                    ^^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/langchain_core/runnables/base.py", line 6006, in invoke
    return self.bound.invoke(
           ^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/langchain_google_genai/chat_models.py", line 5221, in invoke
    return super().invoke(input, config, stop=stop, **kwargs)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/langchain_core/language_models/chat_models.py", line 581, in invoke
    self.generate_prompt(
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/langchain_core/language_models/chat_models.py", line 2099, in generate_prompt
    return self.generate(prompt_messages, stop=stop, callbacks=callbacks, **kwargs)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/langchain_core/language_models/chat_models.py", line 1839, in generate
    self._generate_with_cache(
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/langchain_core/language_models/chat_models.py", line 2256, in _generate_with_cache
    result = self._generate(
             ^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/langchain_google_genai/chat_models.py", line 6135, in _generate
    _handle_client_error(e, request)
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/langchain_google_genai/chat_models.py", line 1483, in _handle_client_error
    raise error_type(msg) from e
langchain_google_genai.chat_models.GoogleRateLimitError: Error calling model 'gemini-3.5-flash-lite' (RESOURCE_EXHAUSTED): 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. \n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 15, model: gemini-3.5-flash-lite, description: Generate content requests per minute limit exceeded on Free Tier. See https://aistudio.google.com/docs/rate-limits.\nPlease retry in 35.721112337s.', 'status': 'RESOURCE_EXHAUSTED', 'details': [{'@type': 'type.googleapis.com/google.rpc.Help', 'links': [{'description': 'Learn more about Gemini API quotas', 'url': 'https://aistudio.google.com/docs/rate-limits'}]}, {'@type': 'type.googleapis.com/google.rpc.QuotaFailure', 'violations': [{'description': 'Generate content requests per minute limit exceeded on Free Tier. See https://aistudio.google.com/docs/rate-limits.', 'quotaMetric': 'generativelanguage.googleapis.com/generate_content_free_tier_requests', 'quotaId': 'GenerateRequestsPerMinutePerProjectPerModel-FreeTier', 'quotaDimensions': {'model': 'gemini-3.5-flash-lite', 'location': 'global'}, 'quotaValue': '15'}]}, {'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '35s'}]}}

{
  "model": "google_genai:gemini-3.5-flash-lite",
  "claims": 5,
  "failed_runs": 0,
  "decision_accuracy": "5/5 (100%)",
  "payout_accuracy": "5/5 (100%)",
  "vehicle_use_accuracy": "5/5 (100%)",
  "review_recall": "2/2 (100%)",
  "straight_through_rate": "20%",
  "fraud_recall": "0/0 (0%)",
  "avg_seconds_per_claim": 40.06,
  "total_tokens": 38693,
  "total_cost_usd": 0.0
}
```

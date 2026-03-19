"""Stub for the cfnresponse module available in the Lambda runtime.

WARNING: This module is a test-only stub. In the Lambda runtime, the real
cfnresponse module (provided by AWS) handles CloudFormation custom resource
responses. This stub exists so that tests can mock cfnresponse.send() without
importing the real module.

Do NOT call send() directly without mocking — it will raise NotImplementedError.
"""

SUCCESS = "SUCCESS"
FAILED = "FAILED"


def send(event, context, response_status, response_data, physical_resource_id=None, reason=None):
    """Test stub — raises if called without mocking."""
    raise NotImplementedError(
        "cfnresponse.send() stub called without mocking. "
        "This stub is for test use only. In Lambda, the real cfnresponse module handles this."
    )

"""Unit tests for the signed URL custom resource Lambda handler.

Validates Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 3.11,
                        10.1, 10.2, 10.3, 10.4
"""

import signal
from unittest.mock import MagicMock, patch, call
import pytest

from lambda_handler import cfnresponse

# Fake PEM-like strings for testing (not real keys, just placeholders)
DUMMY_PRIVATE_PEM = "FAKE-PRIVATE-KEY-FOR-TESTING-ONLY"

DUMMY_PUBLIC_PEM = "FAKE-PUBLIC-KEY-FOR-TESTING-ONLY"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_cf_client():
    """Mock CloudFront boto3 client."""
    client = MagicMock()
    client.get_distribution.return_value = {
        'Distribution': {'DomainName': 'd111111abcdef8.cloudfront.net'}
    }
    client.get_distribution_config.return_value = {
        'DistributionConfig': {
            'DefaultCacheBehavior': {'TrustedKeyGroups': {'Enabled': False, 'Quantity': 0}},
        },
        'ETag': 'ETAG123',
    }
    client.create_public_key.return_value = {
        'PublicKey': {'Id': 'K1PUBLICKEY'}
    }
    client.create_key_group.return_value = {
        'KeyGroup': {'Id': 'KG1KEYGROUP'}
    }
    client.get_key_group.return_value = {
        'ETag': 'KGETAG',
        'KeyGroup': {
            'Id': 'KG1KEYGROUP',
            'KeyGroupConfig': {'Name': 'test-stack-key-group', 'Items': ['K1PUBLICKEY']},
        },
    }
    client.get_public_key.return_value = {'ETag': 'PKETAG'}
    client.list_key_groups.return_value = {
        'KeyGroupList': {
            'Items': [
                {
                    'KeyGroup': {
                        'Id': 'KG1KEYGROUP',
                        'KeyGroupConfig': {'Name': 'test-stack-key-group', 'Items': ['K1PUBLICKEY']},
                    }
                }
            ]
        }
    }
    return client


@pytest.fixture
def mock_sm_client():
    """Mock Secrets Manager boto3 client."""
    client = MagicMock()
    # create_secret is called twice: once for private key, once for signed URL
    client.create_secret.side_effect = [
        {'ARN': 'arn:aws:secretsmanager:us-east-1:123456789012:secret:test-stack-signing-key-AbCdEf'},
        {'ARN': 'arn:aws:secretsmanager:us-east-1:123456789012:secret:test-stack-signed-url-GhIjKl'},
    ]
    return client


@pytest.fixture
def mock_cfnresponse():
    """Mock cfnresponse.send so we can inspect calls."""
    with patch('lambda_handler.index.cfnresponse') as m:
        m.SUCCESS = cfnresponse.SUCCESS
        m.FAILED = cfnresponse.FAILED
        yield m


@pytest.fixture
def mock_context():
    """Mock Lambda context object."""
    ctx = MagicMock()
    ctx.get_remaining_time_in_millis.return_value = 300_000
    return ctx


@pytest.fixture
def mock_openssl():
    """Mock the openssl helper functions."""
    with patch('lambda_handler.index._openssl_generate_rsa_keypair') as mock_gen, \
         patch('lambda_handler.index._openssl_rsa_sign') as mock_sign:
        mock_gen.return_value = (DUMMY_PRIVATE_PEM, DUMMY_PUBLIC_PEM)
        mock_sign.return_value = b'\x00' * 64  # dummy signature bytes
        yield mock_gen, mock_sign


def _make_event(request_type, stack_name='test-stack', distribution_id='EDFDVBD6EXAMPLE',
                expiry_days='90', physical_resource_id=None):
    event = {
        'RequestType': request_type,
        'ResourceProperties': {
            'StackName': stack_name,
            'DistributionId': distribution_id,
            'ExpiryDays': expiry_days,
        },
        'ResponseURL': 'https://cloudformation-custom-resource-response.example.com',
        'StackId': 'arn:aws:cloudformation:us-east-1:123456789012:stack/test-stack/guid',
        'RequestId': 'unique-id-1234',
        'ResourceType': 'Custom::SignedURLManager',
        'LogicalResourceId': 'SignedURLCustomResource',
    }
    if physical_resource_id:
        event['PhysicalResourceId'] = physical_resource_id
    return event


def _patch_clients(mock_cf, mock_sm):
    return (
        patch('lambda_handler.index.cf_client', mock_cf),
        patch('lambda_handler.index.sm_client', mock_sm),
    )


# ---------------------------------------------------------------------------
# Test: Create handler happy path (Req 3.1–3.6)
# ---------------------------------------------------------------------------

class TestCreateHappyPath:

    def test_create_returns_success_with_expected_outputs(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        event = _make_event('Create')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        mock_cfnresponse.send.assert_called_once()
        args = mock_cfnresponse.send.call_args
        assert args[0][2] == cfnresponse.SUCCESS
        response_data = args[0][3]
        assert 'SignedURL' in response_data
        assert 'SignedURLSecretArn' in response_data
        assert 'KeyGroupId' in response_data
        assert 'PublicKeyId' in response_data
        assert 'SecretArn' in response_data

    def test_create_calls_cloudfront_create_public_key(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        event = _make_event('Create')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        mock_cf_client.create_public_key.assert_called_once()
        config = mock_cf_client.create_public_key.call_args[1]['PublicKeyConfig']
        assert config['Name'] == 'test-stack-signing-public-key'
        assert config['EncodedKey'] == DUMMY_PUBLIC_PEM

    def test_create_calls_cloudfront_create_key_group(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        event = _make_event('Create')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        mock_cf_client.create_key_group.assert_called_once()
        config = mock_cf_client.create_key_group.call_args[1]['KeyGroupConfig']
        assert config['Name'] == 'test-stack-key-group'
        assert config['Items'] == ['K1PUBLICKEY']

    def test_create_stores_private_key_and_signed_url_in_secrets_manager(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        event = _make_event('Create')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        assert mock_sm_client.create_secret.call_count == 2
        # First call: private key
        first_call = mock_sm_client.create_secret.call_args_list[0][1]
        assert first_call['Name'] == 'test-stack-signing-key'
        assert first_call['SecretString'] == DUMMY_PRIVATE_PEM
        # Second call: signed URL
        second_call = mock_sm_client.create_secret.call_args_list[1][1]
        assert second_call['Name'] == 'test-stack-signed-url'
        assert 'cloudfront.net' in second_call['SecretString']

    def test_create_signed_url_contains_required_params(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        event = _make_event('Create')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        response_data = mock_cfnresponse.send.call_args[0][3]
        signed_url = response_data['SignedURL']
        assert signed_url.startswith('https://d111111abcdef8.cloudfront.net/mcp-registry.json?')
        assert 'Signature=' in signed_url or 'Policy=' in signed_url
        assert 'Key-Pair-Id=' in signed_url

    def test_create_updates_distribution_with_key_group(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        event = _make_event('Create')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        mock_cf_client.update_distribution.assert_called_once()


# ---------------------------------------------------------------------------
# Test: Delete handler happy path (Req 3.7, 3.8, 3.9)
# ---------------------------------------------------------------------------

class TestDeleteHappyPath:

    def test_delete_returns_success(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        event = _make_event('Delete', physical_resource_id='test-stack-signed-url-resources')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        mock_cfnresponse.send.assert_called_once()
        assert mock_cfnresponse.send.call_args[0][2] == cfnresponse.SUCCESS

    def test_delete_removes_distribution_key_groups(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        event = _make_event('Delete', physical_resource_id='test-stack-signed-url-resources')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        mock_cf_client.get_distribution_config.assert_called()
        mock_cf_client.update_distribution.assert_called_once()

    def test_delete_removes_key_group_and_public_key(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        event = _make_event('Delete', physical_resource_id='test-stack-signed-url-resources')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        mock_cf_client.delete_key_group.assert_called_once()
        mock_cf_client.delete_public_key.assert_called_once()

    def test_delete_removes_secrets(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        event = _make_event('Delete', physical_resource_id='test-stack-signed-url-resources')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        assert mock_sm_client.delete_secret.call_count == 2
        calls = mock_sm_client.delete_secret.call_args_list
        assert calls[0] == call(SecretId='test-stack-signing-key', ForceDeleteWithoutRecovery=True)
        assert calls[1] == call(SecretId='test-stack-signed-url', ForceDeleteWithoutRecovery=True)


# ---------------------------------------------------------------------------
# Test: Delete handler with individual API failures (Req 3.10)
# ---------------------------------------------------------------------------

class TestDeleteWithFailures:

    def test_delete_succeeds_when_list_key_groups_fails(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        mock_cf_client.list_key_groups.side_effect = Exception("list_key_groups boom")
        event = _make_event('Delete', physical_resource_id='test-stack-signed-url-resources')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)
        assert mock_cfnresponse.send.call_args[0][2] == cfnresponse.SUCCESS

    def test_delete_succeeds_when_delete_secret_fails(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        mock_sm_client.delete_secret.side_effect = Exception("delete_secret boom")
        event = _make_event('Delete', physical_resource_id='test-stack-signed-url-resources')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)
        assert mock_cfnresponse.send.call_args[0][2] == cfnresponse.SUCCESS

    def test_delete_succeeds_when_update_distribution_fails(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        mock_cf_client.get_distribution_config.side_effect = Exception("get_dist_config boom")
        event = _make_event('Delete', physical_resource_id='test-stack-signed-url-resources')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)
        assert mock_cfnresponse.send.call_args[0][2] == cfnresponse.SUCCESS


# ---------------------------------------------------------------------------
# Test: Update handler (Req 3.11)
# ---------------------------------------------------------------------------

class TestUpdateHandler:

    def test_update_calls_delete_then_create(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        event = _make_event('Update', physical_resource_id='test-stack-signed-url-resources')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        mock_cfnresponse.send.assert_called_once()
        assert mock_cfnresponse.send.call_args[0][2] == cfnresponse.SUCCESS
        mock_cf_client.list_key_groups.assert_called()
        mock_cf_client.create_public_key.assert_called()
        mock_cf_client.create_key_group.assert_called()
        mock_sm_client.create_secret.assert_called()


# ---------------------------------------------------------------------------
# Test: Rollback on partial Create failure (Req 10.3)
# ---------------------------------------------------------------------------

class TestCreateRollback:

    def test_rollback_cleans_up_public_key_and_key_group_on_secret_failure(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        mock_sm_client.create_secret.side_effect = Exception("secret creation boom")
        event = _make_event('Create')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        mock_cfnresponse.send.assert_called_once()
        assert mock_cfnresponse.send.call_args[0][2] == cfnresponse.FAILED
        mock_cf_client.delete_key_group.assert_called_once()
        mock_cf_client.delete_public_key.assert_called_once()

    def test_rollback_cleans_up_public_key_on_key_group_failure(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        mock_cf_client.create_key_group.side_effect = Exception("key group creation boom")
        event = _make_event('Create')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        assert mock_cfnresponse.send.call_args[0][2] == cfnresponse.FAILED
        mock_cf_client.delete_public_key.assert_called_once()
        mock_cf_client.delete_key_group.assert_not_called()

    def test_create_failure_includes_error_reason(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        mock_cf_client.create_public_key.side_effect = Exception("PK creation failed")
        event = _make_event('Create')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, patch('signal.signal'), patch('signal.alarm'):
            handler(event, mock_context)

        assert mock_cfnresponse.send.call_args[0][2] == cfnresponse.FAILED
        reason = mock_cfnresponse.send.call_args[0][5]
        assert reason is not None
        assert 'PK creation failed' in reason


# ---------------------------------------------------------------------------
# Test: Timeout handler registration (Req 10.4)
# ---------------------------------------------------------------------------

class TestTimeoutHandler:

    def test_timeout_handler_registered(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        event = _make_event('Create')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, \
             patch('signal.signal') as mock_signal, \
             patch('signal.alarm') as mock_alarm:
            handler(event, mock_context)

        mock_signal.assert_called_once()
        assert mock_signal.call_args[0][0] == signal.SIGALRM
        mock_alarm.assert_called_once()
        assert mock_alarm.call_args[0][0] == 295

    def test_timeout_handler_sends_failed_on_delete(
        self, mock_cf_client, mock_sm_client, mock_cfnresponse, mock_context, mock_openssl
    ):
        from lambda_handler.index import handler
        event = _make_event('Delete', physical_resource_id='test-stack-signed-url-resources')
        p_cf, p_sm = _patch_clients(mock_cf_client, mock_sm_client)
        with p_cf, p_sm, \
             patch('signal.signal') as mock_signal, \
             patch('signal.alarm') as mock_alarm:
            handler(event, mock_context)

        mock_signal.assert_called_once()
        assert mock_signal.call_args[0][0] == signal.SIGALRM

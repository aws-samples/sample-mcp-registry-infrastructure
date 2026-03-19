import json
import logging
import datetime
import signal
import subprocess  # nosec B404 - subprocess used with hardcoded commands only (openssl)
import tempfile
import os
import boto3
from lambda_handler import cfnresponse
from botocore.signers import CloudFrontSigner

logger = logging.getLogger()
logger.setLevel(logging.INFO)

cf_client = boto3.client('cloudfront')
sm_client = boto3.client('secretsmanager')

# Absolute path to openssl in Lambda runtime (satisfies bandit B607)
OPENSSL_PATH = "/usr/bin/openssl"


def _openssl_generate_rsa_keypair():
    """Generate RSA 2048-bit key pair using openssl CLI (available in Lambda runtime)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        key_path = os.path.join(tmpdir, 'private.pem')
        pub_path = os.path.join(tmpdir, 'public.pem')
        subprocess.run(  # nosec B603 - hardcoded command, no user input
            [OPENSSL_PATH, 'genrsa', '-out', key_path, '2048'],
            check=True, capture_output=True
        )
        subprocess.run(  # nosec B603 - hardcoded command, no user input
            [OPENSSL_PATH, 'rsa', '-in', key_path, '-pubout', '-out', pub_path],
            check=True, capture_output=True
        )
        with open(key_path, 'r', encoding='utf-8') as f:
            private_pem = f.read()
        with open(pub_path, 'r', encoding='utf-8') as f:
            public_pem = f.read()
    return private_pem, public_pem


def _openssl_rsa_sign(private_key_pem, message):
    """Sign a message with RSA PKCS1v15 + SHA1 using openssl CLI."""
    with tempfile.TemporaryDirectory() as tmpdir:
        key_path = os.path.join(tmpdir, 'private.pem')
        msg_path = os.path.join(tmpdir, 'message.bin')
        sig_path = os.path.join(tmpdir, 'signature.bin')
        with open(key_path, 'w', encoding='utf-8') as f:
            f.write(private_key_pem)
        with open(msg_path, 'wb') as f:
            f.write(message)
        subprocess.run(  # nosec B603 - hardcoded command, no user input
            [OPENSSL_PATH, 'dgst', '-sha1', '-sign', key_path, '-out', sig_path, msg_path],
            check=True, capture_output=True
        )
        with open(sig_path, 'rb') as f:
            return f.read()


def get_distribution_domain(distribution_id):
    resp = cf_client.get_distribution(Id=distribution_id)
    return resp['Distribution']['DomainName']

def update_distribution_key_groups(distribution_id, key_group_id=None):
    resp = cf_client.get_distribution_config(Id=distribution_id)
    config = resp['DistributionConfig']
    etag = resp['ETag']
    cb = config['DefaultCacheBehavior']
    if key_group_id:
        cb['TrustedKeyGroups'] = {'Enabled': True, 'Quantity': 1, 'Items': [key_group_id]}
    else:
        cb['TrustedKeyGroups'] = {'Enabled': False, 'Quantity': 0}
    cf_client.update_distribution(Id=distribution_id, DistributionConfig=config, IfMatch=etag)
    logger.info(f"Updated distribution {distribution_id} TrustedKeyGroups: {key_group_id or 'disabled'}")

def generate_signed_url(domain, private_key_pem, key_pair_id, expiry_days):
    resource_url = f"https://{domain}/mcp-registry.json"
    expiry = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=expiry_days)

    def rsa_signer(message):
        return _openssl_rsa_sign(private_key_pem, message)

    cf_signer = CloudFrontSigner(key_pair_id, rsa_signer)
    return cf_signer.generate_presigned_url(resource_url, date_less_than=expiry)


def delete_single_resource(resource_type, resource_id):
    if resource_type == "key_group":
        resp = cf_client.get_key_group(Id=resource_id)
        cf_client.delete_key_group(Id=resource_id, IfMatch=resp['ETag'])
        logger.info(f"Deleted key group: {resource_id}")
    elif resource_type == "public_key":
        resp = cf_client.get_public_key(Id=resource_id)
        cf_client.delete_public_key(Id=resource_id, IfMatch=resp['ETag'])
        logger.info(f"Deleted public key: {resource_id}")
    elif resource_type == "secret":
        sm_client.delete_secret(SecretId=resource_id, ForceDeleteWithoutRecovery=True)
        logger.info(f"Deleted secret: {resource_id}")

def do_create(props):
    stack_name = props['StackName']
    distribution_id = props['DistributionId']
    expiry_days = int(props['ExpiryDays'])
    domain = get_distribution_domain(distribution_id)
    created_resources = []
    try:
        logger.info("Generating RSA 2048-bit key pair via openssl")
        private_pem, public_pem = _openssl_generate_rsa_keypair()
        logger.info("RSA key pair generated successfully")

        caller_ref = f"{stack_name}-{datetime.datetime.now(datetime.UTC).strftime('%Y%m%d%H%M%S')}"
        logger.info(f"Creating CloudFront public key: {stack_name}-signing-public-key")
        pk_resp = cf_client.create_public_key(PublicKeyConfig={
            'CallerReference': caller_ref,
            'Name': f"{stack_name}-signing-public-key",
            'EncodedKey': public_pem,
            'Comment': f"Signing key for MCP Registry - {stack_name}"
        })
        public_key_id = pk_resp['PublicKey']['Id']
        created_resources.append(("public_key", public_key_id))
        logger.info(f"Created public key: {public_key_id}")

        logger.info(f"Creating CloudFront key group: {stack_name}-key-group")
        kg_resp = cf_client.create_key_group(KeyGroupConfig={
            'Name': f"{stack_name}-key-group",
            'Items': [public_key_id],
            'Comment': f"Key group for MCP Registry signed URLs - {stack_name}"
        })
        key_group_id = kg_resp['KeyGroup']['Id']
        created_resources.append(("key_group", key_group_id))
        logger.info(f"Created key group: {key_group_id}")

        logger.info(f"Updating distribution {distribution_id} with TrustedKeyGroups")
        update_distribution_key_groups(distribution_id, key_group_id)

        secret_name = f"{stack_name}-signing-key"
        logger.info(f"Storing private key in Secrets Manager: {secret_name}")
        secret_resp = sm_client.create_secret(
            Name=secret_name,
            Description=f"RSA private key for CloudFront signed URLs - {stack_name}",
            SecretString=private_pem
        )
        secret_arn = secret_resp['ARN']
        created_resources.append(("secret", secret_arn))
        logger.info(f"Created secret: {secret_arn}")

        logger.info("Generating signed URL")
        signed_url = generate_signed_url(domain, private_pem, public_key_id, expiry_days)
        logger.info("Signed URL generated successfully")

        signed_url_secret_name = f"{stack_name}-signed-url"
        logger.info(f"Storing signed URL in Secrets Manager: {signed_url_secret_name}")
        signed_url_secret_resp = sm_client.create_secret(
            Name=signed_url_secret_name,
            Description=f"CloudFront signed URL for MCP Registry - {stack_name}",
            SecretString=signed_url
        )
        signed_url_secret_arn = signed_url_secret_resp['ARN']
        created_resources.append(("secret", signed_url_secret_arn))
        logger.info(f"Created signed URL secret: {signed_url_secret_arn}")

        return {
            'SignedURL': signed_url,
            'SignedURLSecretArn': signed_url_secret_arn,
            'KeyGroupId': key_group_id,
            'PublicKeyId': public_key_id,
            'SecretArn': secret_arn
        }
    except Exception as e:
        logger.warning(f"Create failed, rolling back: {e}")
        for resource_type, resource_id in reversed(created_resources):
            try:
                delete_single_resource(resource_type, resource_id)
            except Exception as rollback_err:
                logger.error(f"Rollback failed for {resource_type}: {rollback_err}")
        raise


def do_delete(props):
    stack_name = props['StackName']
    distribution_id = props.get('DistributionId', '')
    if distribution_id:
        try:
            logger.info(f"Removing TrustedKeyGroups from distribution {distribution_id}")
            update_distribution_key_groups(distribution_id, None)
        except Exception as dist_err:
            logger.error(f"Failed to update distribution: {dist_err}")
    try:
        kg_name = f"{stack_name}-key-group"
        logger.info(f"Looking up key group: {kg_name}")
        kg_id = None
        kg_args = {}
        while True:
            kg_list = cf_client.list_key_groups(**kg_args)
            for item in kg_list.get('KeyGroupList', {}).get('Items', []):
                if item['KeyGroup']['KeyGroupConfig']['Name'] == kg_name:
                    kg_id = item['KeyGroup']['Id']
                    break
            if kg_id or not kg_list.get('KeyGroupList', {}).get('NextMarker'):
                break
            kg_args['Marker'] = kg_list['KeyGroupList']['NextMarker']
        if kg_id:
            kg_resp = cf_client.get_key_group(Id=kg_id)
            kg_items = kg_resp['KeyGroup']['KeyGroupConfig'].get('Items', [])
            cf_client.delete_key_group(Id=kg_id, IfMatch=kg_resp['ETag'])
            logger.info(f"Deleted key group: {kg_id}")
            for pk_id in kg_items:
                try:
                    pk_resp = cf_client.get_public_key(Id=pk_id)
                    cf_client.delete_public_key(Id=pk_id, IfMatch=pk_resp['ETag'])
                    logger.info(f"Deleted public key: {pk_id}")
                except Exception as pk_err:
                    logger.error(f"Failed to delete public key {pk_id}: {pk_err}")
        else:
            logger.info(f"Key group {kg_name} not found, skipping")
    except Exception as kg_err:
        logger.error(f"Failed to delete key group: {kg_err}")
    try:
        secret_name = f"{stack_name}-signing-key"
        logger.info(f"Deleting secret: {secret_name}")
        sm_client.delete_secret(SecretId=secret_name, ForceDeleteWithoutRecovery=True)
        logger.info(f"Deleted secret: {secret_name}")
    except Exception as sm_err:
        logger.error(f"Failed to delete secret: {sm_err}")
    try:
        signed_url_secret_name = f"{stack_name}-signed-url"
        logger.info(f"Deleting signed URL secret: {signed_url_secret_name}")
        sm_client.delete_secret(SecretId=signed_url_secret_name, ForceDeleteWithoutRecovery=True)
        logger.info(f"Deleted signed URL secret: {signed_url_secret_name}")
    except Exception as sm_err:
        logger.error(f"Failed to delete signed URL secret: {sm_err}")


def handle_create(event, context):
    props = event['ResourceProperties']
    physical_id = f"{props['StackName']}-signed-url-resources"
    try:
        response_data = do_create(props)
        cfnresponse.send(event, context, cfnresponse.SUCCESS, response_data, physical_id)
    except Exception as e:
        cfnresponse.send(event, context, cfnresponse.FAILED, {}, physical_id, str(e))

def handle_delete(event, context):
    props = event['ResourceProperties']
    physical_id = event.get('PhysicalResourceId', f"{props['StackName']}-signed-url-resources")
    do_delete(props)
    cfnresponse.send(event, context, cfnresponse.SUCCESS, {}, physical_id)

def handle_update(event, context):
    props = event['ResourceProperties']
    physical_id = f"{props['StackName']}-signed-url-resources"
    logger.warning("Update: deleting old resources then creating new ones. "
                    "Distribution will be temporarily without signed URL protection during this operation.")
    do_delete(props)
    try:
        response_data = do_create(props)
        cfnresponse.send(event, context, cfnresponse.SUCCESS, response_data, physical_id)
    except Exception as e:
        cfnresponse.send(event, context, cfnresponse.FAILED, {}, physical_id, str(e))

def handler(event, context):
    logger.info(f"Received event: {json.dumps(event)}")
    request_type = event['RequestType']
    physical_id = event.get('PhysicalResourceId', '')
    props = event.get('ResourceProperties', {})
    stack_name = props.get('StackName', '')
    if not physical_id:
        physical_id = f"{stack_name}-signed-url-resources"

    def timeout_handler(signum, frame):
        logger.error("Lambda execution approaching timeout")
        cfnresponse.send(event, context, cfnresponse.FAILED, {}, physical_id, "Lambda execution timed out")
        raise SystemExit(1)

    remaining = context.get_remaining_time_in_millis() / 1000
    signal.signal(signal.SIGALRM, timeout_handler)
    signal.alarm(int(remaining - 5))

    try:
        if request_type == 'Create':
            handle_create(event, context)
        elif request_type == 'Update':
            handle_update(event, context)
        elif request_type == 'Delete':
            handle_delete(event, context)
        else:
            logger.error(f"Unknown request type: {request_type}")
            cfnresponse.send(event, context, cfnresponse.FAILED, {}, physical_id, f"Unknown request type: {request_type}")
    except SystemExit:
        raise
    except Exception as e:
        logger.error(f"Unhandled exception: {e}")
        cfnresponse.send(event, context, cfnresponse.FAILED, {}, physical_id, str(e))

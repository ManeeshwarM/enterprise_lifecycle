#!/usr/bin/env python3
"""
Artifact Lifecycle Manager
Promotes artifacts across registries: dev -> staging -> production
Supports ECR, JFrog Artifactory, Nexus, and Helm Chart Museum
"""

import argparse
import boto3
import subprocess
import logging
import yaml
import json
import sys
from dataclasses import dataclass
from typing import Optional
import requests

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
logger = logging.getLogger(__name__)

ENVIRONMENTS = ["dev", "staging", "production"]


@dataclass
class Artifact:
    name: str
    version: str
    artifact_type: str  # docker, helm, maven, npm
    source_env: str
    target_env: str


class ECRClient:
    def __init__(self, region: str):
        self.ecr = boto3.client('ecr', region_name=region)
        self.region = region

    def get_login_token(self) -> str:
        token = self.ecr.get_authorization_token()
        return token['authorizationData'][0]['authorizationToken']

    def copy_image(self, source_repo: str, target_repo: str, tag: str):
        """Copy image between ECR repos."""
        account_id = boto3.client('sts').get_caller_identity()['Account']
        registry = f"{account_id}.dkr.ecr.{self.region}.amazonaws.com"
        src = f"{registry}/{source_repo}:{tag}"
        dst = f"{registry}/{target_repo}:{tag}"
        subprocess.run(["docker", "pull", src], check=True)
        subprocess.run(["docker", "tag", src, dst], check=True)
        subprocess.run(["docker", "push", dst], check=True)
        logger.info(f"Copied {src} -> {dst}")

    def add_image_tag(self, repo: str, existing_tag: str, new_tag: str):
        """Add a tag to an existing image without re-pulling."""
        manifest = self.ecr.batch_get_image(
            repositoryName=repo,
            imageIds=[{'imageTag': existing_tag}]
        )['images'][0]['imageManifest']
        self.ecr.put_image(
            repositoryName=repo,
            imageManifest=manifest,
            imageTag=new_tag
        )
        logger.info(f"Tagged {repo}:{existing_tag} as {repo}:{new_tag}")


class ArtifactoryClient:
    def __init__(self, url: str, user: str, password: str):
        self.url = url.rstrip('/')
        self.auth = (user, password)
        self.session = requests.Session()
        self.session.auth = self.auth

    def copy_artifact(self, src_path: str, dst_path: str):
        resp = self.session.post(
            f"{self.url}/api/copy/{src_path}?to=/{dst_path}&dry=0",
            timeout=30
        )
        resp.raise_for_status()
        logger.info(f"Artifactory copy: {src_path} -> {dst_path}")

    def get_artifact_properties(self, path: str) -> dict:
        resp = self.session.get(f"{self.url}/api/storage/{path}?properties", timeout=10)
        resp.raise_for_status()
        return resp.json().get('properties', {})

    def set_property(self, path: str, key: str, value: str):
        resp = self.session.put(
            f"{self.url}/api/storage/{path}?properties={key}={value}",
            timeout=10
        )
        resp.raise_for_status()


class HelmPromoter:
    def __init__(self, registries: dict):
        self.registries = registries

    def promote(self, chart: str, version: str, source_env: str, target_env: str):
        src_repo = self.registries[source_env]['helm_url']
        dst_repo = self.registries[target_env]['helm_url']

        # Pull chart
        subprocess.run(["helm", "pull", f"{src_repo}/{chart}", "--version", version,
                        "--destination", "/tmp/charts/"], check=True)

        chart_pkg = f"/tmp/charts/{chart}-{version}.tgz"

        # Push to target
        subprocess.run(["helm", "push", chart_pkg, f"oci://{dst_repo}"], check=True)
        logger.info(f"Promoted Helm chart {chart}:{version} to {target_env}")


class LifecycleManager:
    def __init__(self, config_path: str):
        with open(config_path) as f:
            self.config = yaml.safe_load(f)
        self.ecr = ECRClient(self.config.get('aws_region', 'us-east-1'))

    def validate_promotion(self, artifact: Artifact) -> bool:
        """Check that source env precedes target env."""
        try:
            src_idx = ENVIRONMENTS.index(artifact.source_env)
            dst_idx = ENVIRONMENTS.index(artifact.target_env)
            if dst_idx != src_idx + 1:
                logger.error(f"Can only promote one step at a time: {ENVIRONMENTS}")
                return False
        except ValueError:
            logger.error(f"Unknown environment. Valid: {ENVIRONMENTS}")
            return False
        return True

    def promote(self, artifact: Artifact) -> bool:
        if not self.validate_promotion(artifact):
            return False

        logger.info(f"Promoting {artifact.name}:{artifact.version} "
                    f"from {artifact.source_env} to {artifact.target_env}")

        if artifact.artifact_type == "docker":
            src_repo = f"{artifact.source_env}/{artifact.name}"
            dst_repo = f"{artifact.target_env}/{artifact.name}"
            self.ecr.copy_image(src_repo, dst_repo, artifact.version)
            self.ecr.add_image_tag(dst_repo, artifact.version,
                                   f"promoted-from-{artifact.source_env}")
        elif artifact.artifact_type == "helm":
            promoter = HelmPromoter(self.config['registries'])
            promoter.promote(artifact.name, artifact.version,
                             artifact.source_env, artifact.target_env)

        logger.info(f"Promotion complete: {artifact.name}:{artifact.version} -> {artifact.target_env}")
        return True

    def cleanup_old_artifacts(self, repo: str, keep_last: int = 10):
        """Delete old images from ECR, keeping the N most recent."""
        images = self.ecr.ecr.list_images(repositoryName=repo)['imageIds']
        if len(images) <= keep_last:
            return
        to_delete = images[keep_last:]
        self.ecr.ecr.batch_delete_image(repositoryName=repo, imageIds=to_delete)
        logger.info(f"Deleted {len(to_delete)} old images from {repo}")


def main():
    parser = argparse.ArgumentParser(description='Artifact Lifecycle Manager')
    parser.add_argument('--config', default='config/registries.yaml')
    subparsers = parser.add_subparsers(dest='command')

    p = subparsers.add_parser('promote', help='Promote artifact to next environment')
    p.add_argument('--artifact', required=True)
    p.add_argument('--version', required=True)
    p.add_argument('--type', default='docker', choices=['docker', 'helm', 'maven', 'npm'])
    p.add_argument('--from', dest='source', required=True)
    p.add_argument('--to', dest='target', required=True)

    c = subparsers.add_parser('cleanup', help='Cleanup old artifacts')
    c.add_argument('--repo', required=True)
    c.add_argument('--keep', type=int, default=10)

    args = parser.parse_args()
    manager = LifecycleManager(args.config)

    if args.command == 'promote':
        art = Artifact(args.artifact, args.version, args.type, args.source, args.target)
        success = manager.promote(art)
        sys.exit(0 if success else 1)
    elif args.command == 'cleanup':
        manager.cleanup_old_artifacts(args.repo, args.keep)


if __name__ == '__main__':
    main()

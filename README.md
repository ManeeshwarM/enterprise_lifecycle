# Enterprise Artifact Lifecycle

Centralized artifact management platform supporting JFrog Artifactory, Nexus, ECR, Helm, and Docker Registry across 150+ client environments.

## Key Metrics
- **Deploy Cycles**: ↓45%
- **Failed Releases**: ↓28%
- **Client Environments**: 150+

## Tech Stack
JFrog Artifactory · Nexus · ECR · Helm · Docker Registry

## Features
- Unified artifact promotion pipeline (dev → staging → production)
- Automated cleanup policies with retention management
- Cross-registry replication (Artifactory ↔ ECR ↔ Nexus)
- Helm chart versioning and rollback
- SBOM generation for all artifacts

## Getting Started

```bash
# Configure artifact registries
cp config/registries.yaml.example config/registries.yaml
# Edit with your registry endpoints

# Run artifact sync
python src/artifact_sync.py --config config/registries.yaml

# Promote artifact through environments
python src/promote.py --artifact myapp --version 1.2.3 --from staging --to production
```

## Artifact Promotion Flow
```
Build → dev-registry → [scan + test] → staging-registry → [approval] → prod-registry
```

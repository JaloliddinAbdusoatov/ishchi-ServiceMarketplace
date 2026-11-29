# Production release checklist

Record the timestamp, reviewer and evidence for each gate.

- [ ] The reviewed source includes all Phase 1/2 migrations, frontend assets and tests. Verify final registry digests, provenance, SBOM and current dependency advisories.
- [ ] Owner controls the public-key trust mount, offline signer and release identity. Confirm time synchronization, bounded scopes, ticket removal and key rotation.
- [ ] Verify project, network and volume identities, runtime users and only loopback port 8443. Check Docker access, disk capacity, restart after Windows login and power/sleep settings.
- [ ] Check the real Windows ACLs and secret mounts as every service UID. Verify writable data volumes, read-only keys, matching leaf/SAN/CA and denial of wrong CA or host. Review expiration monitoring.
- [ ] Rehearse an empty PostgreSQL installation through orders 0009. Verify schema ownership, denied DDL and role assumption by runtime, read-only backup account, trigger execution and full application writes.
- [ ] Check Redis TLS, anonymous rejection, command/key ACLs, cache and OTP lock release, memory exhaustion and fail-closed recovery.
- [ ] Exercise same-origin browser authentication, JWT refresh, CSRF, uploads, attachment access, direct-order privacy and assignment transactions using separately approved rehearsal fixtures.
- [ ] Verify Cloudflare Access/MFA on admin paths, actual connector peer and private Host override, visitor-header overwrite, distinct client limits, correct scheme and continued test-subdomain availability.
- [ ] Check SMS is disabled and logs, frontend and image layers contain no credentials. Review every subdomain before any HSTS preload request.
- [ ] Verify a quiet checkpoint, off-device encrypted copy, independent erasure record and recovery keys. Record drill results, recovery time and data loss window. Test owner alerts independently of laptop availability.

# A/B storage candidate — Review 86–90 (partial)

Experimental copy-only branch. Based on 6c07e30 and prior tested storage module 28e7611 from Review 81–85. Do not merge/install or import unique data. No real private instance accessed.

Standalone: python -m cognitive_os.vault_cli INSTANCE --research-copy OPERATION. Main CLI delegation is added but not tested against a complete checkout. Supported operations: ingest BATCH SOURCE, search RELATIVE_PATH, verify BATCH, backup DESTINATION, status. Only the private candidate scope; existing state_database validation; separate SQLite advisory lock for candidate CLI callers. No OS isolation or actual project permissions. The explicit flag does not prove a disposable instance. Backup must be outside checkout and instance. Restore remains isolated, not active. No dashboard route, full history replay or full product-state restore.

Local partial test fixture contained the exact baseline check_instance.py, cognitive_os/private_state.py and cognitive_os/policy.py and tested candidate/wrapper. 28 checks passed after fixing a relocated mock target. This is not the original 53-test regression. Full checkout blocked by container DNS; the main CLI delegation is untested. No Windows/independent-media/power-loss/visitor acceptance. Preserve old code and instance state. Further integration and acceptance required.

# Releasing Metascrub

1. Set the version everywhere (`tests/test_version.py` lists the files), date the
   changelog, and merge to `main` through a pull request with every check green.
2. Tag the merged commit and push the tag:

   ```bash
   git tag -a v1.2.3 origin/main -m "Metascrub 1.2.3"
   git push origin v1.2.3
   ```

3. GitHub builds the installers into a **draft** release. Users do not see it.
4. On the computer that holds the signing key, sign and publish it:

   ```bash
   python3 scripts/sign_release.py v1.2.3
   ```

Publishing the draft by hand on GitHub skips the signature. Installed apps then
refuse that update.

## The signing key

- It lives in `~/.tauri/metascrub-updater.key` on the release computer. The public
  half is `PUBLIC_KEYS` in `src/metascrub/core/updater.py`.
- **Do not store it on GitHub**, not even as an Actions secret: anyone in control
  of the account could use it there, which is what signing protects against.
- **Keep an offline backup.** If the key is lost, installed copies accept no more
  updates and everyone has to reinstall by hand.
- If it leaks or must be replaced, ship a release signed with the old key that
  lists both public keys, then sign later releases with the new key.

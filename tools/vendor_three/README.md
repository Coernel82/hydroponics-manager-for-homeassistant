# Vendored three.js (stage 3D)

`custom_components/hydroponics_manager/www/vendor/three.min.js` is three.js 0.186.1 (MIT, licence text in
`www/vendor/three.LICENSE.txt`) with its `OrbitControls` addon, bundled into one minified ES module. Home Assistant cannot
install npm packages, so the file is part of the integration. The panel loads it only by a dynamic `import()` when the
view "3D (realistic)" is chosen; every other view never downloads it.

Rebuild (versions pinned in `package.json` and `package-lock.json`):

```
cd tools/vendor_three
npm ci
osv-scanner scan source -r .
npx esbuild entry.js --bundle --format=esm --minify --legal-comments=inline --outfile=../../custom_components/hydroponics_manager/www/vendor/three.min.js
```

Check after a rebuild: the `@license` header is still at the top of the file, and the OSV scan reports no issues.
Before raising a version: the new release must be at least two weeks old, and the scan must be clean.

Built 2026-11-04: three 0.186.1 (2026-09-24), esbuild 0.28.2 (2026-08-08); OSV scan (osv-scanner 2.7.0): no issues.
Size: 762 198 bytes, 193 930 bytes gzip-compressed.

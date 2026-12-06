/* Exercise the production classifier isolated from the DOM regrouping. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../core/static/core/executive-nav-v1.js'), 'utf8');
const end = source.indexOf('function run()');
assert.ok(end > 0);
const context = { URL, location: { href: 'https://staff.example/' } };
vm.runInNewContext(source.slice(0, end) + 'globalThis.classify = classify;})();', context);
for (const label of ['خدمات و درمان‌ها', 'Hizmetler ve Tedaviler', 'Services and treatments']) {
  assert.equal(context.classify({ href: '/settings/catalog/', textContent: label }), 'تنظیمات');
  assert.equal(context.classify({ href: '/settings/catalog/?category=device', textContent: label }), 'تنظیمات');
}
assert.equal(context.classify({ href: '/reports/', textContent: 'Reports' }), 'مدیریت');
assert.equal(context.classify({ href: '/doctor/', textContent: 'Doctor' }), 'درمان');
assert.equal(context.classify({ href: '/finance/', textContent: 'Finance' }), 'مالی');
assert.equal(context.classify({ href: '/settings/catalogue/', textContent: 'Other route' }), 'مدیریت');
console.log('10 navigation classification checks passed.');

const {readFileSync}=require('node:fs'), {runInNewContext}=require('node:vm'), {strict:assert}=require('node:assert');
const source=readFileSync('core/templates/core/base.html','utf8').match(/<script>\s*(\/\* Global money-entry convention:[\s\S]*?)<\/script>/)[1];
const cb={};const forms=[];
function input(name,label,value,exempt,step){
 const mockLabel={textContent:label,childNodes:[],parentNode:{insertBefore(){} }};
 const x={id:name,dataset:exempt?{moneyExempt:'1'}:{},type:'number',name,value,step,classList:{add(){}},setAttribute(){},closest:n=>n==='label'?mockLabel:null};
 const f={dataset:{},querySelector(){return null;},querySelectorAll(q){return q==='input'?[x]:x.dataset.moneyMillionReady?[x]:[]},addEventListener(k,fn){f[k]=fn}};
 x.form=f;forms.push(f);return x;
}
const native=[
 input('unit_price_million','قیمت واحد (میلیون تومان)','5.5',false,'0.001'),
 input('price_toman','قیمت (میلیون تومان)','30',true,'0.001'),
 input('base_price_toman','تعرفه پایه (میلیون تومان)','12.5',true,'0.001'),
 input('req-amount_million','مبلغ (میلیون تومان)','32.5',false,'any'),
 input('corrected_amount','مبلغ صحیح (میلیون تومان)','0.125',true,'0.001'),
];
const raw=input('price_toman','قیمت (تومان)','30000000',false,'1');
const ria=input('transaction_value','مبلغ (ریال)','300000000',false,'1');
const document={querySelector(){return null;},querySelectorAll(){return [...native,raw,ria];},createElement(){return {};},addEventListener(k,f){cb[k]=f;}};
runInNewContext(source,{document,MutationObserver:class{observe(){}},CSS:{escape:x=>x},Node:{TEXT_NODE:3}});
cb.DOMContentLoaded();
assert.deepEqual(native.map(x=>x.value),['5.5','30','12.5','32.5','0.125']);
assert.equal(native[3].step,'any');assert.equal(raw.value,'30');assert.equal(ria.value,'30');
native.forEach(x=>assert.equal(x.form.submit,undefined));raw.form.submit();ria.form.submit();
assert.equal(raw.value,'30000000');assert.equal(ria.value,'300000000');
console.log('Seven forms: native millions unchanged, legacy toman and rial still convert once.');

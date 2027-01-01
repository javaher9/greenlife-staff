(function(){'use strict';const root=document.querySelector('.talent-bank');if(!root)return;
root.addEventListener('click',async e=>{const button=e.target.closest('button[data-copy]');if(!button)return;
const msg=document.querySelector('#talent-copy-feedback');
try{await navigator.clipboard.writeText(button.dataset.copy);msg.textContent='لینک کپی شد.'}
catch(_){const input=button.closest('.talent-link').querySelector('input');input.focus();input.select();msg.textContent='لینک انتخاب شد؛ گزینه کپی را بزنید.'}
});
})();

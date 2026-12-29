(() => {
  const rows=document.getElementById('mlActionRows'), total=document.getElementById('id_actions-TOTAL_FORMS'), tpl=document.getElementById('mlEmptyAction'), add=document.getElementById('mlAddAction'), count=document.getElementById('mlActionCount');
  if (!(rows && total && tpl && add && count)) return;
  const max=12;
  const renumber=()=>{
    const items=[...rows.querySelectorAll('.ml-action-form')];
    items.forEach((row,i)=>{
      row.querySelector('[data-number]').textContent=String(i+1);
      row.querySelector('.ml-remove').disabled=items.length===1;
      row.querySelectorAll('[name],[id],[for],[aria-describedby]').forEach(node=>{
        for(const attr of ['name','id','for','aria-describedby']){
          if(node.hasAttribute(attr)) node.setAttribute(attr,node.getAttribute(attr).replace(/actions-\d+-/g,`actions-${i}-`));
        }
      });
    });
    total.value=items.length;
    count.textContent=`${items.length} از ${max} مصوبه`;
    add.disabled=items.length>=max;
  };
  add.addEventListener('click',()=>{
    if(rows.children.length>=max) return;
    rows.insertAdjacentHTML('beforeend',tpl.innerHTML.replaceAll('__prefix__',String(rows.children.length)));
    renumber();
    rows.lastElementChild.querySelector('input[name$="-title"]')?.focus();
  });
  rows.addEventListener('click',event=>{
    const button=event.target.closest('.ml-remove');
    if(!button || rows.children.length<=1) return;
    button.closest('.ml-action-form').remove();
    renumber();
    add.focus();
  });
  renumber();
})();

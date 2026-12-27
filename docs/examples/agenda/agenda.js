const form = document.querySelector('form');
const topics = [];
function render() {
  const list = document.querySelector('ol');
  list.replaceChildren();
  const lines = topics.map(({topic, owner}, i) => (i+1) + '. ' + topic + ' (' + owner + ')');
  lines.forEach((line, i) => {
    const row = document.createElement('li');
    const title = document.createElement('span');
    title.textContent = line;
    const up = document.createElement('button');
    up.textContent = '위로';
    up.disabled = !i;
    up.onclick = () => {
      if (i) topics.splice(i-1, 0, ...topics.splice(i, 1));
      render();
    };
    const remove = document.createElement('button');
    remove.textContent = '삭제';
    remove.onclick = () => { topics.splice(i, 1); render(); };
    row.append(title, up, remove);
    list.append(row);
  });
  document.querySelector('textarea').value = lines.join('\n');
}
form.querySelector('button').onclick = () => {
  if (!form.reportValidity()) return;
  const topic = form.elements.topic.value.trim();
  const owner = form.elements.owner.value.trim();
  if (!topic || !owner) return;
  topics.push({topic, owner});
  render();
  form.reset();
  form.elements.topic.focus();
};

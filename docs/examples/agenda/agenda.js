const form = document.querySelector('form');
let topics = [];

function render() {
  const list = document.querySelector('ol');
  list.replaceChildren();
  const lines = topics.map(({topic, owner}, i) => (i+1) + '. ' + topic + ' (' + owner + ')');
  lines.forEach((line, i) => {
    const row = document.createElement('li');
    const title = document.createElement('span');
    title.textContent = line;
    const up = document.createElement('button');
    up.type = 'button';
    up.textContent = '위로';
    up.disabled = !i;
    up.onclick = () => {
      if (i) topics.splice(i-1, 0, ...topics.splice(i, 1));
      changed();
    };
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.textContent = '삭제';
    remove.onclick = () => { topics.splice(i, 1); changed(); };
    row.append(title, up, remove);
    list.append(row);
  });
  document.querySelector('textarea').value = lines.join('\n');
}

function changed() {
  render();
  window.galpiWork?.save({v: 1, topics});
}

form.querySelector('button').onclick = () => {
  if (!form.reportValidity()) return;
  const topic = form.elements.topic.value.trim();
  const owner = form.elements.owner.value.trim();
  if (!topic || !owner) return;
  topics.push({topic, owner});
  form.reset();
  changed();
  form.elements.topic.focus();
};

function valid(text, max) {
  return typeof text === 'string' && text.length <= max && text.trim() !== '';
}

window.galpiWork?.onRestore(state => {
  if (state?.v !== 1 || !Array.isArray(state.topics) ||
      !state.topics.every(row => valid(row?.topic, 120) && valid(row.owner, 40))) return false;
  topics = state.topics.map(({topic, owner}) => ({topic, owner}));
  render();
  return true;
});

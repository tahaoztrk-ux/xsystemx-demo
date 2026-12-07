import { alertUser, api, button, content, empty, entry, field, fieldGrid, show, stack, table, today, workspace } from './ui.js';
import { calendarScreen, dashboardScreen, financeScreen } from './finance.js';
import { salesScreen } from './sales.js';
import { displayScreen, stockScreen } from './stock.js';

const screens = {
  'ana-sayfa': dashboardScreen,
  'hizli-satis': salesScreen,
  'urunler-ve-stok': stockScreen,
  vitrin: displayScreen,
  'kasa-ve-finans': financeScreen,
  takvim: calendarScreen,
};

const roles = [['admin', 'Yönetici'], ['cashier', 'Kasiyer'], ['purchasing', 'Satın Alma'],
  ['warehouse', 'Depo ve Lojistik'], ['accounting', 'Muhasebe']];

function userForm(user = {}) {
  const id = user.user_id;
  const assigned = (user.roles || '').split(',');
  const fields = [fieldGrid(field('username', 'Kullanıcı adı', { required: true, value: user.username, maxlength: 100 }),
    field('display_name', 'Görünen ad', { required: true, value: user.display_name, maxlength: 160 }),
    field('password', id ? 'Yeni parola (isteğe bağlı)' : 'Parola', { type: 'password', minlength: 12, required: !id, autocomplete: 'new-password' }),
    field('is_active', 'Etkin', { type: 'checkbox', value: user.is_active ?? true })),
  fieldGrid(roles.map(([key, name]) => field(`role_${key}`, name, { type: 'checkbox', value: assigned.includes(key) })))];
  entry(id ? 'Kullanıcıyı Düzenle' : 'Yeni Kullanıcı', fields, id ? `/api/users/${id}` : '/api/users', showUsers, {
    transform: (data) => {
      const selected = roles.filter(([key]) => data[`role_${key}`]).map(([key]) => key);
      return { username: data.username, display_name: data.display_name, password: data.password, is_active: data.is_active, roles: selected };
    },
  });
}

async function showUsers() {
  const users = await api('/api/users');
  show('Kullanıcılar ve Roller', stack(button('Yeni Kullanıcı', () => userForm(), true), table([
    ['Kullanıcı', 'username'], ['Görünen ad', 'display_name'],
    ['Roller', (item) => roles.filter(([role]) => (item.roles || '').split(',').includes(role)).map(([, name]) => name).join(', ')],
    ['Durum', (item) => item.is_active ? 'Etkin' : 'Kapalı'],
    ['', (item) => item.username !== '__demo_seed__' && button('Düzenle', () => userForm(item))],
  ], users)));
}

document.querySelector('#manage-users')?.addEventListener('click', () => showUsers().catch((error) => alertUser(error.message, true)));
document.querySelector('#business-date').textContent = new Intl.DateTimeFormat('tr-TR', { dateStyle: 'full' })
  .format(new Date(`${today()}T12:00:00`));

try {
  content.replaceChildren(await screens[workspace.dataset.screen]());
} catch (error) {
  content.replaceChildren(empty(error.message));
  alertUser(error.message, true);
}

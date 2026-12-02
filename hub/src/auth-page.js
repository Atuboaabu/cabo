import { createAuthService } from './auth-service.js';
import { isEmail } from './mock-auth.js';
import { initTheme } from './theme.js';
import { showToast } from './toast.js';

initTheme();
const auth = createAuthService();
const returnTo = new URLSearchParams(location.search).get('return_to') ?? '';

const tabs = document.querySelectorAll('[data-tab]');
const panels = {
  login: document.getElementById('panel-login'),
  register: document.getElementById('panel-register')
};
const loginForm = document.getElementById('loginForm');
const registerForm = document.getElementById('registerForm');
const loginMsg = document.getElementById('loginMsg');
const registerMsg = document.getElementById('registerMsg');
const sendCode = document.getElementById('sendCode');
const codeHint = document.getElementById('codeHint');
const authNote = document.getElementById('authNote');
const loginSubmit = loginForm.querySelector('button[type="submit"]');
const registerSubmit = registerForm.querySelector('button[type="submit"]');

function applyModeCopy() {
  if (auth.mode === 'mock') {
    codeHint.textContent = '演示环境不会真实发送邮件，输入任意 6 位数字即可。';
    authNote.textContent = '演示版：账号仅保存在当前浏览器，不会上传数据';
  }
}
applyModeCopy();

function setBusy(button, busy, busyText) {
  if (!button.dataset.label) button.dataset.label = button.textContent;
  button.disabled = busy;
  button.textContent = busy ? busyText : button.dataset.label;
}

const RESEND_COOLDOWN_SECONDS = 60;
const MOCK_RESEND_COOLDOWN_SECONDS = 5;
let resendTimer = null;

function stopResendCountdown() {
  if (resendTimer !== null) {
    clearInterval(resendTimer);
    resendTimer = null;
  }
}

function startResendCountdown(seconds) {
  stopResendCountdown();
  const availableAt = Date.now() + seconds * 1000;
  const tick = () => {
    const remaining = Math.ceil((availableAt - Date.now()) / 1000);
    if (remaining <= 0) {
      stopResendCountdown();
      sendCode.disabled = false;
      sendCode.textContent = '发送验证码';
      return;
    }
    sendCode.disabled = true;
    sendCode.textContent = `${remaining}s 后可重发`;
  };
  tick();
  resendTimer = setInterval(tick, 1000);
}

function selectTab(name) {
  tabs.forEach((tab) => {
    tab.setAttribute('aria-pressed', String(tab.dataset.tab === name));
  });
  Object.keys(panels).forEach((key) => {
    panels[key].hidden = key !== name;
  });
  try {
    history.replaceState(null, '', `${location.pathname}${location.search}#${name}`);
  } catch { /* history unavailable */ }
}

function showMessage(element, type, text) {
  element.textContent = text;
  element.className = `form-msg is-${type}`;
  element.hidden = false;
}

function clearMessage(element) {
  element.hidden = true;
  element.textContent = '';
}

const NICKNAME_PATTERN = /^[\p{L}\p{N}_-]{2,20}$/u;

function validateRegistration({ nickname, email, code, password, confirmPassword }) {
  if (!nickname) return { field: 'nickname', message: '请填写用户昵称' };
  if (!NICKNAME_PATTERN.test(nickname)) {
    return {
      field: 'nickname',
      message: '昵称需为 2–20 位，只能包含中文、字母、数字、下划线或短横线'
    };
  }
  if (!email) return { field: 'email', message: '请填写邮箱' };
  if (!isEmail(email)) return { field: 'email', message: '邮箱格式不正确' };
  if (!code) return { field: 'code', message: '请输入邮箱验证码' };
  if (!/^\d{6}$/.test(code)) return { field: 'code', message: '验证码应为 6 位数字' };
  if (!password) return { field: 'password', message: '请设置密码' };
  const passwordLength = Array.from(password).length;
  if (passwordLength < 8 || passwordLength > 128) {
    return { field: 'password', message: '密码长度需为 8–128 位' };
  }
  if (!confirmPassword) return { field: 'confirm', message: '请再次输入密码' };
  if (password !== confirmPassword) {
    return { field: 'confirm', message: '两次输入的密码不一致' };
  }
  return null;
}

tabs.forEach((tab) => {
  tab.addEventListener('click', () => selectTab(tab.dataset.tab));
});
document.querySelectorAll('[data-switch]').forEach((link) => {
  link.addEventListener('click', (event) => {
    event.preventDefault();
    selectTab(link.dataset.switch);
  });
});
selectTab(location.hash === '#register' ? 'register' : 'login');

loginForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  clearMessage(loginMsg);
  const data = new FormData(loginForm);

  setBusy(loginSubmit, true, '登录中…');
  const result = await auth.login({
    email: data.get('email'),
    password: data.get('password')
  });
  if (!result.ok) {
    setBusy(loginSubmit, false);
    showMessage(loginMsg, 'error', result.error.message);
    return;
  }

  if (returnTo) {
    const continued = await auth.continueTo(returnTo);
    if (!continued.ok) {
      setBusy(loginSubmit, false);
      showMessage(loginMsg, 'error', continued.error.message);
      return;
    }
    location.assign(continued.redirectTo);
    return;
  }
  location.assign('./index.html');
});

registerForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  clearMessage(registerMsg);
  const data = new FormData(registerForm);
  const nickname = String(data.get('nickname') ?? '').trim();
  const email = String(data.get('email') ?? '').trim();
  const code = String(data.get('code') ?? '').trim();
  const password = String(data.get('password') ?? '');
  const confirmPassword = String(data.get('confirm') ?? '');

  const validationError = validateRegistration({
    nickname,
    email,
    code,
    password,
    confirmPassword
  });
  if (validationError) {
    showMessage(registerMsg, 'error', validationError.message);
    const field = registerForm.elements.namedItem(validationError.field);
    if (field) field.focus();
    return;
  }

  setBusy(registerSubmit, true, '提交中…');
  const result = await auth.register({
    displayName: nickname,
    email,
    code,
    password,
    confirmPassword
  });
  if (!result.ok) {
    setBusy(registerSubmit, false);
    showMessage(registerMsg, 'error', result.error.message);
    return;
  }

  registerForm.reset();
  loginForm.elements.namedItem('email').value = email;
  setBusy(registerSubmit, false);
  selectTab('login');
  showMessage(loginMsg, 'success', '注册成功，请使用邮箱登录');
  loginForm.elements.namedItem('password').focus();
});

sendCode.addEventListener('click', async () => {
  clearMessage(registerMsg);
  const email = registerForm.elements.namedItem('email').value.trim();
  if (!email) {
    showMessage(registerMsg, 'error', '请先填写邮箱');
    registerForm.elements.namedItem('email').focus();
    return;
  }
  if (!isEmail(email)) {
    showMessage(registerMsg, 'error', '邮箱格式不正确');
    registerForm.elements.namedItem('email').focus();
    return;
  }

  sendCode.disabled = true;
  sendCode.textContent = '发送中…';
  const result = await auth.requestCode(email);
  if (!result.ok) {
    sendCode.disabled = false;
    sendCode.textContent = '发送验证码';
    showMessage(registerMsg, 'error', result.error.message);
    return;
  }

  startResendCountdown(
    auth.mode === 'mock' ? MOCK_RESEND_COOLDOWN_SECONDS : RESEND_COOLDOWN_SECONDS
  );
});

document.addEventListener('click', (event) => {
  const target = event.target.closest('[data-placeholder]');
  if (!target) return;
  event.preventDefault();
  showToast(target.dataset.placeholder || '入口演示：功能待接入');
});

async function bootstrap() {
  const session = await auth.session();
  if (!session) return;

  if (!returnTo) {
    location.replace('./index.html');
    return;
  }

  const result = await auth.continueTo(returnTo);
  if (result.ok) {
    location.replace(result.redirectTo);
    return;
  }
  showMessage(loginMsg, 'error', result.error.message);
}

bootstrap();

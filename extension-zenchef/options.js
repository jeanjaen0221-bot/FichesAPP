import { profil } from './profil.js'
const etat = document.querySelector('#etat')
const { origine, message } = await chrome.storage.local.get(['origine', 'message'])
document.querySelector('#url').value = origine || ''
etat.textContent = message || (profil ? 'Prêt à associer.' : 'Profil Zenchef à valider avant le premier essai.')
document.querySelector('form').onsubmit = async e => {
  e.preventDefault()
  try {
    const url = new URL(document.querySelector('#url').value)
    if (url.protocol !== 'https:' || !/(^|\.)zenchef\.com$/.test(url.hostname) || url.port || url.username || url.password)
      throw Error('Saisir une adresse HTTPS Zenchef.')
    if (!await chrome.permissions.request({ origins: [url.origin + '/*'] })) throw Error('Permission de site requise.')
    await chrome.storage.local.set({ origine: url.origin, secret: document.querySelector('#secret').value })
    document.querySelector('#secret').value = ''
    etat.textContent = profil ? 'Poste associé.' : 'Poste configuré. Profil Zenchef à valider.'
  } catch (e) { etat.textContent = e.message }
}
document.querySelector('#pause').onclick = async () => {
  await chrome.storage.local.remove(['secret', 'origine'])
  etat.textContent = 'Poste désactivé.'
}

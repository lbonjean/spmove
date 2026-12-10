import {createApp} from 'vue'
import {createRouter, createWebHistory, RouterView} from 'vue-router'
import PrimeVue from 'primevue/config'
import Aura from '@primeuix/themes/aura'
import App from './App.vue'
const router = createRouter({history:createWebHistory(),routes:[{path:'/',component:App}]})
createApp(RouterView).use(router).use(PrimeVue,{theme:{preset:Aura,options:{darkModeSelector:false}}}).mount('#app')

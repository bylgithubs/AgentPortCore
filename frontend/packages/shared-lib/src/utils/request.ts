import axios from 'axios'

export const engineClient = axios.create({
  baseURL: '/api/engine',
  timeout: 30000,
})

export const productClient = axios.create({
  baseURL: '/api/product',
  timeout: 30000,
})
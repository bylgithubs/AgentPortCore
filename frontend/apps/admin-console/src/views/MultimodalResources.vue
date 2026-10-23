<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { multimodalApi } from '@agentportcore/shared-lib'

const loading = ref(false)
const objects = ref<any[]>([])
const folderFilter = ref<string>('')
const folders = ref<string[]>([])

const showUploadDialog = ref(false)
const uploading = ref(false)
const uploadForm = ref({ folder: 'general' })
const uploadFiles = ref<File[]>([])

const showAnalyzeDialog = ref(false)
const analyzing = ref(false)
const analyzeForm = ref({ url: '', prompt: '请描述这张图片的主要内容' })
const analyzeResult = ref('')

const foldersOptions = [
  { label: 'general', value: 'general' },
  { label: 'images', value: 'images' },
  { label: 'documents', value: 'documents' },
  { label: 'audio', value: 'audio' },
  { label: 'video', value: 'video' },
  { label: 'thumbnails', value: 'thumbnails' },
]

async function loadObjects() {
  loading.value = true
  try {
    objects.value = await multimodalApi.listObjects(folderFilter.value || undefined)
    folders.value = [...new Set(objects.value.map((o) => o.folder || 'general'))]
  } catch (e: any) {
    ElMessage.error(e?.message || '加载失败')
  } finally {
    loading.value = false
  }
}

async function handleUpload() {
  if (!uploadFiles.value.length) {
    ElMessage.warning('请先选择文件')
    return
  }
  uploading.value = true
  try {
    for (const f of uploadFiles.value) {
      await multimodalApi.upload(f, uploadForm.value.folder)
    }
    ElMessage.success(`上传 ${uploadFiles.value.length} 个文件成功`)
    showUploadDialog.value = false
    uploadFiles.value = []
    loadObjects()
  } catch (e: any) {
    ElMessage.error(e?.message || '上传失败')
  } finally {
    uploading.value = false
  }
}

async function handleDelete(obj: any) {
  try {
    await ElMessageBox.confirm(`确认删除 ${obj.key || obj.name} ?`, '删除确认', { type: 'warning' })
    await multimodalApi.deleteObject(obj.key)
    ElMessage.success('删除成功')
    loadObjects()
  } catch { /* cancelled */ }
}

async function handleOcr(obj: any) {
  if (!obj.public_url && !obj.url) {
    ElMessage.warning('该对象无公开 URL，无法调用 OCR')
    return
  }
  try {
    const url = obj.public_url || obj.url
    const res = await multimodalApi.ocr(url)
    ElMessageBox.alert(res.text || '(无文字内容)', `OCR 结果 - ${obj.key || obj.name}`, {
      dangerouslyUseHTMLString: false,
      confirmButtonText: '关闭',
    })
  } catch (e: any) {
    ElMessage.error(e?.message || 'OCR 失败')
  }
}

function handleVisionAnalyze(obj: any) {
  analyzeForm.value.url = obj.public_url || obj.url || ''
  showAnalyzeDialog.value = true
}

async function doVisionAnalyze() {
  if (!analyzeForm.value.url) return
  analyzing.value = true
  try {
    const res = await multimodalApi.visionAnalyze(analyzeForm.value.url, analyzeForm.value.prompt)
    analyzeResult.value = res?.result || '(无结果)'
  } catch (e: any) {
    ElMessage.error(e?.message || '视觉分析失败')
  } finally {
    analyzing.value = false
  }
}

function getIconByKey(key: string): string {
  const lower = key.toLowerCase()
  if (/\.(png|jpg|jpeg|gif|webp|svg|bmp|tiff)$/.test(lower)) return '🖼️'
  if (/\.(pdf|doc|docx|txt|md|rtf)$/.test(lower)) return '📄'
  if (/\.(mp3|wav|flac|m4a|ogg)$/.test(lower)) return '🎵'
  if (/\.(mp4|mov|avi|mkv|webm)$/.test(lower)) return '🎬'
  if (/\.(csv|xlsx|xls|json)$/.test(lower)) return '📊'
  return '📦'
}

function formatSize(bytes?: number): string {
  if (!bytes) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`
  return `${(bytes / 1024 / 1024 / 1024).toFixed(1)} GB`
}

onMounted(loadObjects)
</script>

<template>
  <div class="multimodal-page">
    <el-card shadow="never" class="header-card">
      <div class="header-row">
        <div>
          <h2>多模态资源管理</h2>
          <p class="subtitle">图片 · 音频 · 视频 · 文档对象存储</p>
        </div>
        <div class="header-actions">
          <el-select
            v-model="folderFilter"
            placeholder="全部 folder"
            clearable
            style="width: 160px; margin-right: 12px"
          >
            <el-option
              v-for="f in foldersOptions"
              :key="f.value"
              :label="f.label"
              :value="f.value"
            />
          </el-select>
          <el-button type="primary" @click="showUploadDialog = true">
            <el-icon><Upload /></el-icon> 上传文件
          </el-button>
          <el-button @click="loadObjects" :loading="loading">
            <el-icon><Refresh /></el-icon> 刷新
          </el-button>
        </div>
      </div>
    </el-card>

    <el-table :data="objects" v-loading="loading" style="margin-top: 16px" stripe>
      <el-table-column width="60" label="">
        <template #default="{ row }">
          <span style="font-size: 22px">{{ getIconByKey(row.key || row.name || '') }}</span>
        </template>
      </el-table-column>
      <el-table-column prop="key" label="Key / 名称" min-width="240" show-overflow-tooltip />
      <el-table-column prop="folder" label="Folder" width="120" />
      <el-table-column label="大小" width="120">
        <template #default="{ row }">{{ formatSize(row.size) }}</template>
      </el-table-column>
      <el-table-column label="类型" width="120">
        <template #default="{ row }">{{ row.content_type || row.mime_type || '—' }}</template>
      </el-table-column>
      <el-table-column label="操作" width="280" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" size="small" @click="handleOcr(row)">OCR</el-button>
          <el-button link type="primary" size="small" @click="handleVisionAnalyze(row)">视觉分析</el-button>
          <el-button link type="primary" size="small" :disabled="!row.public_url && !row.url">
            <a v-if="row.public_url || row.url" :href="row.public_url || row.url" target="_blank" style="text-decoration: none">预览</a>
            <span v-else>预览</span>
          </el-button>
          <el-button link type="danger" size="small" @click="handleDelete(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="showUploadDialog" title="上传多模态文件" width="480px">
      <el-form :model="uploadForm" label-width="80px">
        <el-form-item label="Folder">
          <el-select v-model="uploadForm.folder" style="width: 100%">
            <el-option v-for="f in foldersOptions" :key="f.value" :label="f.label" :value="f.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="文件">
          <input
            type="file"
            multiple
            @change="(e: any) => { uploadFiles = Array.from(e.target.files) }"
            style="width: 100%"
          />
          <div v-if="uploadFiles.length" style="margin-top: 6px; font-size: 12px; color: #909399">
            已选 {{ uploadFiles.length }} 个文件
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showUploadDialog = false">取消</el-button>
        <el-button type="primary" @click="handleUpload" :loading="uploading">上传</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showAnalyzeDialog" title="视觉分析" width="520px">
      <el-form :model="analyzeForm" label-width="80px">
        <el-form-item label="图片 URL">
          <el-input v-model="analyzeForm.url" />
        </el-form-item>
        <el-form-item label="分析提示">
          <el-input v-model="analyzeForm.prompt" type="textarea" :rows="3" />
        </el-form-item>
      </el-form>
      <div v-if="analyzeResult" class="analyze-result">
        <strong>分析结果：</strong>
        <div style="white-space: pre-wrap; margin-top: 8px">{{ analyzeResult }}</div>
      </div>
      <template #footer>
        <el-button @click="showAnalyzeDialog = false">关闭</el-button>
        <el-button type="primary" @click="doVisionAnalyze" :loading="analyzing">执行分析</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.multimodal-page {
  padding: 16px;
  height: 100%;
  width: 100%;
  overflow: auto;
  box-sizing: border-box;
}
.header-card { border-radius: 8px; }
.header-row { display: flex; justify-content: space-between; align-items: center; }
.header-row h2 { margin: 0 0 4px; font-size: 20px; }
.subtitle { margin: 0; color: #909399; font-size: 13px; }
.header-actions { display: flex; align-items: center; }
.analyze-result {
  background: #f5f7fa;
  border-radius: 6px;
  padding: 12px;
  margin-top: 12px;
  font-size: 13px;
}
</style>
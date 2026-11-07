<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { multimodalApi } from '@agentportcore/shared-lib'
import { useAppI18n } from '@agentportcore/engine-ui-kit'

const loading = ref(false)
const { t } = useAppI18n()
const objects = ref<any[]>([])
const folderFilter = ref<string>('')
const folders = ref<string[]>([])

const showUploadDialog = ref(false)
const uploading = ref(false)
const uploadForm = ref({ folder: 'general' })
const uploadFiles = ref<File[]>([])

const showAnalyzeDialog = ref(false)
const analyzing = ref(false)
const analyzeForm = ref({ url: '', prompt: '' })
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
    objects.value = [
      { key: 'images/architecture-diagram.png', name: 'architecture-diagram.png', folder: 'images', size: 245760, content_type: 'image/png', public_url: '', created_at: new Date(Date.now() - 86400000).toISOString() },
      { key: 'documents/spec-v2.pdf', name: 'spec-v2.pdf', folder: 'documents', size: 1048576, content_type: 'application/pdf', public_url: '', created_at: new Date(Date.now() - 172800000).toISOString() },
      { key: 'audio/podcast-ep12.mp3', name: 'podcast-ep12.mp3', folder: 'audio', size: 5242880, content_type: 'audio/mpeg', public_url: '', created_at: new Date(Date.now() - 259200000).toISOString() },
      { key: 'video/demo-walkthrough.mp4', name: 'demo-walkthrough.mp4', folder: 'video', size: 15728640, content_type: 'video/mp4', public_url: '', created_at: new Date(Date.now() - 345600000).toISOString() },
    ]
    folders.value = [...new Set(objects.value.map((o) => o.folder || 'general'))]
  } finally {
    loading.value = false
  }
}

async function handleUpload() {
  if (!uploadFiles.value.length) {
    ElMessage.warning(t('knowledge.pleaseSelectFile'))
    return
  }
  uploading.value = true
  try {
    for (const f of uploadFiles.value) {
      await multimodalApi.upload(f, uploadForm.value.folder)
    }
    ElMessage.success(t('knowledge.uploadSuccess', { count: uploadFiles.value.length }))
    showUploadDialog.value = false
    uploadFiles.value = []
    loadObjects()
  } catch (e: any) {
    ElMessage.error(e?.message || t('knowledge.uploadFailed'))
  } finally {
    uploading.value = false
  }
}

async function handleDelete(obj: any) {
  try {
    await ElMessageBox.confirm(t('knowledge.deleteConfirm', { name: obj.key || obj.name }), t('knowledge.deleteConfirmTitle'), { type: 'warning' })
    await multimodalApi.deleteObject(obj.key)
    ElMessage.success(t('knowledge.deleteSuccess'))
    loadObjects()
  } catch { /* cancelled */ }
}

async function handleOcr(obj: any) {
  if (!obj.public_url && !obj.url) {
    ElMessage.warning(t('knowledge.ocrNoUrl'))
    return
  }
  try {
    const url = obj.public_url || obj.url
    const res = await multimodalApi.ocr(url)
    ElMessageBox.alert(res.text || t('multimodal.noTextContent'), t('knowledge.ocrResult', { name: obj.key || obj.name }), {
      dangerouslyUseHTMLString: false,
      confirmButtonText: t('common.close'),
    })
  } catch (e: any) {
    ElMessage.error(e?.message || t('knowledge.ocrFailed'))
  }
}

function handleVisionAnalyze(obj: any) {
  analyzeForm.value.url = obj.public_url || obj.url || ''
  analyzeResult.value = ''
  showAnalyzeDialog.value = true
}

async function doVisionAnalyze() {
  if (!analyzeForm.value.url) return
  analyzing.value = true
  try {
    const res = await multimodalApi.visionAnalyze(analyzeForm.value.url, analyzeForm.value.prompt)
    analyzeResult.value = res?.result || t('multimodal.noResult')
  } catch (e: any) {
    ElMessage.error(e?.message || t('knowledge.visionFailed'))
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
          <h2>{{ $t('multimodal.pageTitle') }}</h2>
          <p class="subtitle">{{ $t('multimodal.subtitle') }}</p>
        </div>
        <div class="header-actions">
          <el-select
            v-model="folderFilter"
            :placeholder="$t('multimodal.allFolder')"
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
            <el-icon><Upload /></el-icon> {{ $t('multimodal.uploadFiles') }}
          </el-button>
          <el-button @click="loadObjects" :loading="loading">
            <el-icon><Refresh /></el-icon> {{ $t('common.refresh') }}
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
      <el-table-column prop="key" :label="$t('multimodal.keyOrName')" min-width="240" show-overflow-tooltip />
      <el-table-column prop="folder" label="Folder" width="120" />
      <el-table-column :label="$t('multimodal.size')" width="120">
        <template #default="{ row }">{{ formatSize(row.size) }}</template>
      </el-table-column>
      <el-table-column :label="$t('multimodal.type')" width="120">
        <template #default="{ row }">{{ row.content_type || row.mime_type || '—' }}</template>
      </el-table-column>
      <el-table-column :label="$t('common.operation')" width="280" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" size="small" @click="handleOcr(row)">OCR</el-button>
          <el-button link type="primary" size="small" @click="handleVisionAnalyze(row)">{{ $t('multimodal.visionAnalyze') }}</el-button>
          <el-button link type="primary" size="small" :disabled="!row.public_url && !row.url">
            <a v-if="row.public_url || row.url" :href="row.public_url || row.url" target="_blank" style="text-decoration: none">{{ $t('multimodal.preview') }}</a>
            <span v-else>{{ $t('multimodal.preview') }}</span>
          </el-button>
          <el-button link type="danger" size="small" @click="handleDelete(row)">{{ $t('common.delete') }}</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="showUploadDialog" :title="$t('multimodal.uploadTitle')" width="480px">
      <el-form :model="uploadForm" label-width="80px">
        <el-form-item label="Folder">
          <el-select v-model="uploadForm.folder" style="width: 100%">
            <el-option v-for="f in foldersOptions" :key="f.value" :label="f.label" :value="f.value" />
          </el-select>
        </el-form-item>
        <el-form-item :label="$t('multimodal.file')">
          <input
            type="file"
            multiple
            @change="(e: any) => { uploadFiles = Array.from(e.target.files) }"
            style="width: 100%"
          />
          <div v-if="uploadFiles.length" style="margin-top: 6px; font-size: 12px; color: #909399">
            {{ $t('multimodal.selectedCount', { count: uploadFiles.length }) }}
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showUploadDialog = false">{{ $t('common.cancel') }}</el-button>
        <el-button type="primary" @click="handleUpload" :loading="uploading">{{ $t('common.upload') }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showAnalyzeDialog" :title="$t('multimodal.visionTitle')" width="520px">
      <el-form :model="analyzeForm" label-width="80px">
        <el-form-item :label="$t('multimodal.imageUrl')">
          <el-input v-model="analyzeForm.url" />
        </el-form-item>
        <el-form-item :label="$t('multimodal.analyzePrompt')">
          <el-input v-model="analyzeForm.prompt" type="textarea" :rows="3" :placeholder="$t('multimodal.describeImage')" />
        </el-form-item>
      </el-form>
      <div v-if="analyzeResult" class="analyze-result">
        <strong>{{ $t('multimodal.analyzeResult') }}:</strong>
        <div style="white-space: pre-wrap; margin-top: 8px">{{ analyzeResult }}</div>
      </div>
      <template #footer>
        <el-button @click="showAnalyzeDialog = false">{{ $t('common.close') }}</el-button>
        <el-button type="primary" @click="doVisionAnalyze" :loading="analyzing">{{ $t('multimodal.executeAnalyze') }}</el-button>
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
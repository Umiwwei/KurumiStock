<template>
  <div class="modal fade" id="articleDetailModal" tabindex="-1">
    <div class="modal-dialog modal-xl">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title">{{ article?.title }}</h5>
          <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
        </div>
        <div class="modal-body">
          <div class="row">
            <div class="col-md-4">
              <p><strong>作者：</strong>{{ article?.author }}</p>
              <p><strong>分类：</strong>{{ article?.category }}</p>
              <p><strong>发布时间：</strong>{{ formatDate(article?.publishDate) }}</p>
            </div>
            <div class="col-md-8">
              <div v-html="article?.content"></div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
import { defineComponent, ref } from 'vue'
import { Modal } from 'bootstrap'
import { formatDate } from '@/core/helpers/date-helper'

export default defineComponent({
  name: 'ArticleDetailModal',
  setup() {
    const article = ref<any>(null)
    const modalInstance = ref<Modal | null>(null)

    const show = (articleDetail: any) => {
      article.value = articleDetail
      modalInstance.value = new Modal(document.getElementById('articleDetailModal')!)
      modalInstance.value.show()
    }

    return {
      article,
      show,
      formatDate
    }
  }
})
</script>

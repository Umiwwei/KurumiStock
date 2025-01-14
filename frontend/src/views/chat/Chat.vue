<template>
  <!--begin::Layout-->
  <div class="d-flex flex-column flex-lg-row">
    <!--begin::Sidebar-->
    <div
      class="flex-column flex-lg-row-auto w-100 w-lg-300px w-xl-400px mb-10 mb-lg-0"
    >
      <!--begin::Contacts-->
      <div class="card card-flush">

        <!--begin::Card header-->
        <div class="card-header pt-7" id="kt_chat_contacts_header">
          <div class="fw-bold fs-5 d-flex justify-content-center align-items-center w-100">
            <span>好友列表</span>
          </div>


          <!--end::Form-->
          <div class="d-flex justify-content-between w-100">
            <!--begin::Form-->
            <form class="w-50 position-relative" autocomplete="off">
              <!--begin::Icon-->
              <KTIcon
                icon-name="magnifier"
                icon-class="fs-2 fs-lg-1 text-gray-500 position-absolute top-50 ms-5 translate-middle-y"
              />
              <!--end::Icon-->

              <!--begin::Input-->
              <input
                type="text"
                class="form-control form-control-solid px-15"
                name="search"
                value=""
                placeholder="搜索"
              />
              <!--end::Input-->
            </form>
            <button class="btn btn-primary" @click="showAddFriendModal">添加好友</button>
          </div>
        </div>
        <!--end::Card header-->

        <!--begin::Card body-->
        <div class="card-body pt-5" id="kt_chat_contacts_body">

          <!--begin::List-->
          <div
            class="scroll-y me-n5 pe-5 h-200px h-lg-auto"
            data-kt-scroll="true"
            data-kt-scroll-activate="{default: false, lg: true}"
            data-kt-scroll-max-height="auto"
            data-kt-scroll-dependencies="#kt_header, #kt_toolbar, #kt_footer, #kt_chat_contacts_header"
            data-kt-scroll-wrappers="#kt_content, #kt_chat_contacts_body"
            data-kt-scroll-offset="0px"
          >

            <template v-for="(item, index) in contacts" :key="index">
              <div class="d-flex flex-stack py-4">
                <!--begin::Details-->

                <div class="d-flex align-items-center">
                  <!--begin::Avatar-->
                  <div class="symbol symbol-45px symbol-circle">
                    <img v-if="item.image" :src="item.image" alt="" />
                    <span
                      v-else
                      :class="`bg-light-${item.color} text-${item.color}`"
                      class="symbol-label fs-6 fw-bold"
                      >{{ item.name.charAt(0) }}</span
                    >
                    <div
                      v-if="item.online"
                      class="symbol-badge bg-success start-100 top-100 border-4 h-15px w-15px ms-n2 mt-n2"
                    ></div>
                  </div>
                  <!--end::Avatar-->
                  <!--begin::Details-->
                  <div class="ms-5">
                    <a
                      href="#"
                      class="fs-5 fw-bold text-gray-900 text-hover-primary mb-2"
                      @click="windowId=item;console.log('change'+JSON.stringify(windowId));get_window_messages();"
                      >{{ item.name }}</a
                    >
                    <div class="fw-semibold text-gray-500">
                      备注:{{ item.nickName }}
                    </div>
                  </div>
                  <!--end::Details-->
                </div>
                <!--end::Details-->

                <!--begin::Lat seen-->
                <div class="d-flex flex-column align-items-end ms-2">
                  <button
                  class="btn btn-primary"
                  @click="showAddSourceModal(item)"
                  >编辑</button>

                </div>
                <!--end::Lat seen-->
              </div>
            </template>
          </div>
          <!--end::List-->
        </div>
        <!--end::Card body-->
      </div>
      <!--end::Contacts-->
    </div>
    <!--end::Sidebar-->

    <!--begin::Content-->
    <div class="flex-lg-row-fluid ms-lg-7 ms-xl-10">
      <!--begin::Messenger-->
      <div class="card" id="kt_chat_messenger">
        <!--begin::Card header-->
        <div class="card-header" id="kt_chat_messenger_header">
          <!--begin::Title-->
          <div class="card-title">
            <!--begin::User-->
            <div class="d-flex justify-content-center flex-column me-3">
              <div v-if="isGroupChat" class="symbol-group symbol-hover">
                <div class="symbol symbol-35px symbol-circle">
                  <img
                    alt="Pic"
                    :src="getAssetPath('media/avatars/300-5.jpg')"
                  />
                </div>
                <div class="symbol symbol-35px symbol-circle">
                  <img
                    alt="Pic"
                    :src="getAssetPath('media/avatars/300-25.jpg')"
                  />
                </div>
                <div class="symbol symbol-35px symbol-circle">
                  <span class="symbol-label bg-light-warning text-warning 40px"
                    >M</span
                  >
                </div>
                <div class="symbol symbol-35px symbol-circle">
                  <img
                    alt="Pic"
                    :src="getAssetPath('media/avatars/300-9.jpg')"
                  />
                </div>
                <div class="symbol symbol-35px symbol-circle">
                  <span class="symbol-label bg-light-danger text-danger 40px"
                    >O</span
                  >
                </div>
                <div class="symbol symbol-35px symbol-circle">
                  <span class="symbol-label bg-light-primary text-primary 40px"
                    >N</span
                  >
                </div>
                <div class="symbol symbol-35px symbol-circle">
                  <img
                    alt="Pic"
                    :src="getAssetPath('media/avatars/300-23.jpg')"
                  />
                </div>
                <a
                  href="#"
                  class="symbol symbol-35px symbol-circle"
                  data-bs-toggle="modal"
                  data-bs-target="#kt_modal_view_users"
                >
                  <span
                    class="symbol-label fs-8 fw-bold"
                    data-bs-toggle="tooltip"
                    data-bs-trigger="hover"
                    title=""
                    data-bs-original-title="View more users"
                    >+42</span
                  >
                </a>
                <!--end::All users-->
              </div>
              <template v-else>
                <a
                  href="#"
                  class="fs-4 fw-bold text-gray-900 text-hover-primary me-1 mb-2 lh-1"
                  >{{windowId.nickName!='无'?windowId.nickName:windowId.name}}</a
                >

                <!--begin::Info-->
                <div class="mb-0 lh-1">
                  <span
                    class="badge badge-success badge-circle w-10px h-10px me-1"
                  ></span>
                  <span class="fs-7 fw-semibold text-gray-500">在线</span>
                </div>
                <!--end::Info-->
              </template>
            </div>
            <!--end::User-->
          </div>
          <!--end::Title-->

          <!--begin::Card toolbar-->
          <div class="card-toolbar">
            <!--begin::Menu-->
            <div class="me-n3">
              <button
                class="btn btn-sm btn-icon btn-active-light-primary"
                data-kt-menu-trigger="click"
                data-kt-menu-placement="bottom-end"
                data-kt-menu-flip="top-end"
              >
                <i class="bi bi-three-dots fs-2"></i>
              </button>
              <Dropdown4></Dropdown4>
            </div>
            <!--end::Menu-->
          </div>
          <!--end::Card toolbar-->
        </div>
        <!--end::Card header-->

        <!--begin::Card body-->
        <div class="card-body" id="kt_chat_messenger_body">
          <!--begin::Messages-->
          <div
            class="scroll-y me-n5 pe-5 h-300px h-lg-auto"
            ref="messagesRef"
            data-kt-element="messages"
            data-kt-scroll="true"
            data-kt-scroll-activate="{default: false, lg: true}"
            data-kt-scroll-max-height="auto"
            data-kt-scroll-dependencies="#kt_header, #kt_app_header, #kt_app_toolbar, #kt_toolbar, #kt_footer, #kt_app_footer, #kt_chat_messenger_header, #kt_chat_messenger_footer"
            data-kt-scroll-wrappers="#kt_content, #kt_app_content, #kt_chat_messenger_body"
            data-kt-scroll-offset="5px"
          >
            <template v-for="(item, index) in messages" :key="index">
              <MessageIn
                ref="messagesInRef"
                v-if="item.type === 'in'"
                :name="item.name"
                :image="item.image"
                :time="item.time"
                :text="item.text"
              ></MessageIn>
              <MessageOut
                ref="messagesOutRef"
                v-if="item.type === 'out'"
                :image="item.image"
                :time="item.time"
                :text="item.text"
              ></MessageOut>
            </template>
          </div>
          <!--end::Messages-->
        </div>
        <!--end::Card body-->

        <!--begin::Card footer-->
        <div class="card-footer pt-4" id="kt_chat_messenger_footer">
          <!--begin::Input-->
          <input
            v-model="newMessageText"
            @keydown.enter="addNewMessage"
            class="form-control form-control-flush mb-3"
            data-kt-element="input"
            placeholder="Type a message"
          />
          <!--end::Input-->

          <!--begin:Toolbar-->
          <div class="d-flex flex-stack">
            <!--begin::Actions-->
            <div class="d-flex align-items-center me-2">
              <button
                class="btn btn-sm btn-icon btn-active-light-primary me-1"
                type="button"
                data-bs-toggle="tooltip"
                title="Coming soon"
              >
                <i class="bi bi-paperclip fs-3"></i>
              </button>
              <button
                class="btn btn-sm btn-icon btn-active-light-primary me-1"
                type="button"
                data-bs-toggle="tooltip"
                title="Coming soon"
              >
                <i class="bi bi-upload fs-3"></i>
              </button>
            </div>
            <!--end::Actions-->

            <!--begin::Send-->
            <button
              @click="addNewMessage"
              class="btn btn-primary"
              type="button"
              data-kt-element="send"
            >
              Send
            </button>
            <!--end::Send-->
          </div>
          <!--end::Toolbar-->
        </div>
        <!--end::Card footer-->
      </div>

      <!--end::Messenger-->
    </div>
    <!-- 添加/编辑RSS源模态框 -->
    <FriendModal
      ref="sourceModal"
      @save="saveModifyNickName"
      @delete="deleteFriend"
    />
    <FriendAddModal
      ref="addModal"
     @add="addFriend"
      ></FriendAddModal>
    <!--end::Content-->
  </div>
  <!--end::Layout-->
</template>

<script lang="ts">
import { getAssetPath } from "@/core/helpers/assets";
import { computed, defineComponent, ref } from "vue";
import { useRoute } from "vue-router";
import Dropdown4 from "@/components/dropdown/Dropdown4.vue";
import MessageIn from "@/components/messenger-parts/MessageIn.vue";
import MessageOut from "@/components/messenger-parts/MessageOut.vue";
import apiService from "@/core/services/ApiService";
import axios from "axios";
import JwtService from "@/core/services/JwtService";

import FriendModal from "@/views/chat/ChatOperateModal.vue";
import { ElMessage, ElMessageBox } from "element-plus";
import FriendAddModal from "@/views/chat/ChatAddModal.vue";

interface KTMessage {
  type: string;
  name?: string;
  image: string;
  time: string;
  text: string;
}
interface Friend {
  image?: string;
  name: string;
  nickName: string;
  time: string;
  color: string;
  id: string;
  messageWindow:string;
}
interface  currentUser{
  name:string;
  userId?:string;
}
export default defineComponent({
  name: "private-chat",
  components: {
    FriendAddModal,
    FriendModal,
    MessageIn,
    MessageOut,
    Dropdown4,
  },
  setup() {
    const messagesRef = ref<null | HTMLElement>(null);
    const messagesInRef = ref<null | HTMLElement>(null);
    const messagesOutRef = ref<null | HTMLElement>(null);
    const sourceModal = ref<InstanceType<typeof FriendModal> | null>(null)
    const addModal=ref<InstanceType<typeof FriendAddModal>|null>(null);
    const modifyInitData=ref({friendId:1,
      currentUserId:1,name:"hasaci"})
    const windowId=ref<Friend|null>(      {
      name: "hasaci",
      nickName: "friend1",
      time: "1 week",
      color: "danger",
      id:"1",
      messageWindow:"1"
    });
    const currentUser=ref<currentUser>();
    const route = useRoute();
    let contacts=ref<Array<Friend>>([
      {
        name: "hasaci",
        nickName: "10",
        time: "1 week",
        color: "danger",
        id:"1"
      },])
    let messages = ref<Array<KTMessage>>([
      {
        type: "in",
        name: "Brian Cox",
        image: getAssetPath("media/avatars/300-25.jpg"),
        time: "5 Hours",
        text: "How likely are you to recommend our company to your friends and family ?",
      },
    ]);

    const newMessageText = ref("");
    const StrTime=function(D,fmt)
    {//Date转换为字串表达(D=Date或Date的字串,fmt=格式，目前只支持"yyyy,mm,dd,hh,nn,ss"几个符号)
      if(String==D.constructor || Number==D.constructor)
        D=new Date(D);
      let d=(100000000+10000*D.getFullYear()+100*(D.getMonth()+1)+D.getDate()).toString();
      let t=(1000000+10000*D.getHours()+100*D.getMinutes()+D.getSeconds()).toString();
      return fmt.replace("yyyy",d.substr(1,4)).replace("mm",d.substr(5,2)).replace("dd",d.substr(7,2)).replace(
        "hh",t.substr(1,2)).replace("nn",t.substr(3,2)).replace("ss",t.substr(5,2)).replace("yy",d.substr(3,2));
    };

    const getFriendInfo = async function(url, object) {
      try {
        const res = await apiService.post(url); // 使用 await 来等待异步操作
        console.log(res);
        object.name = res.data.username;
        console.log(object);
      } catch (err) {
        console.log(err);
      }
    }
    const handleFriendList = async function(records) { // 将函数声明为 async
      let list = [];

      for (let i of records) { // 使用 for...of 循环更适合异步操作
        let object = {};
        console.log(i);

        // let begin_time = i.begin_date;
        object.time =  "1天前";
        object.color = "danger";
        object.name = "hasaci"; // 初始值
        object.nickName = i.friendNickName? i.friendNickName:"无";
        object.id=i.friendId;
        object.messageWindow=i.messageWindow;
        let queryUserId = i.friendId;
        let url = "/users/" + queryUserId;
        console.log("url:" + url);

        await getFriendInfo(url, object); // 使用 await 等待异步函数执行完毕
        console.log(JSON.stringify(object));
        list.push(object); // 异步操作完成后再推入 windows 数组
        windowId.value=object;
        // if(windowId.value==null){
        //   windowId.value=object;
        // }
        // else{
        //   if(windowId.value.id=object.id){
        //     windowId.value=object;
        //     get_window_messages();
        //
        //   }

        // }

      }

      contacts.value = list; // 更新 contacts
      console.log("contacts after:", JSON.stringify(contacts.value));
    };
    const getFriendListByUserId=function(userid){
      let url="/chat/get_friend_list/"+userid;
      console.log(url);
      apiService.post(url)
        .then(res=>{
          console.log(res);
          let records=res.data;
          handleFriendList(records);
        })
        .catch(err=>{
          console.log(err);
        })
    };
    const getChatMessageByMessageId=function(){

    }
    const addNewMessage = () => {
      if (!newMessageText.value) {
        return;
      }

      messages.value.push({
        type: "out",
        image: getAssetPath("media/avatars/300-1.jpg"),
        time: "Just now",
        text: newMessageText.value,
      });
      let datas={};
      datas.sender=currentUser.value?.name;//这里要改
      datas.sendTime=StrTime(new Date(),"yyyy-mm-dd hh:nn:ss");

      datas.message=newMessageText.value;
      datas.windowId=windowId.value.messageWindow;
      console.log("add_message_data"+datas);
      let url="/chat/add_message"
      axios.post(url,datas)
        .then(res=>{
          console.log(res);
        })
        .catch(err=>{
          console.log(err);
        })
      setTimeout(() => {
        if (messagesRef.value) {
          messagesRef.value.scrollTop = messagesRef.value.scrollHeight;
        }
      }, 1);

      newMessageText.value = "";

    };
    const handleMessage=function(records){
      let message=[];
      for(let record of records){
        let object={};
        console.log(record);
        if(windowId.value.name!=record.sender){
          object.type="out";
          object.name="you"
          object.image=getAssetPath("media/avatars/300-1.jpg");
        }
        else{
          object.type="in";
          object.image=getAssetPath("media/avatars/300-25.jpg");
          object.name=windowId.value.name;
        }

        object.time=record.sendTime;
        object.text=record.message;
        message.push(object);
      }
      messages.value=message;
    }
    const get_window_messages=function(){
      let url="/chat/get_window_message/"+windowId.value.messageWindow;
      axios.get(url)
        .then(res=>{
          console.log(res);
          handleMessage(res.data);
        })
        .catch(err=>{
          console.log(err);
        })

    }
    const isGroupChat = computed(() => {
      return route.path.indexOf("/group-chat") !== -1;
    });
    const showAddSourceModal = (item) => {
      let obj={};

      obj.friendId=item.id;
      obj.name=item.nickName;
      obj.currentUserId=currentUser.value.userId;
      console.log("obj"+JSON.stringify(obj));
      sourceModal.value?.show(obj)
    }
    //执行块
    const getuserInfo = async function(userId) {
      try {
        let url="/users/"+userId;
        const res = await apiService.post(url); // 使用 await 来等待异步操作
        console.log(res);
        let obj={};
        obj.name=res.data.username;
        obj.userId=userId;
        currentUser.value=obj;
        console.log(currentUser.value);
        // currentUser.value=res.data.name;


      } catch (err) {
        console.log(err);
      }
    }
    const saveModifyNickName=(sourceData)=>{
      console.log("nick"+JSON.stringify(sourceData));
      let url="/chat/modify_nickName"
      let data={};
      data.userId=currentUser.value?.userId;
      data.friendId=sourceData.friendId;
      data.friendNickName=sourceData.name;
      console.log(data);
      apiService.post(url,data)
        .then(res=>{
          console.log(res.data);
          getFriendListByUserId(JwtService.getToken());
          ElMessage.success("更新成功!");
        })
        .catch(err=>{
          console.log(err);
        })

    }
    const deleteFriend = (sourceData) => {
      // 弹出确认对话框
      ElMessageBox.confirm(
        '确认删除好友？', // 提示消息
        '删除好友？', // 标题
        {
          confirmButtonText: '删除', // 确认按钮文字
          cancelButtonText: '取消', // 取消按钮文字
          type: 'warning', // 设置对话框类型，警告类型
        }
      )
        .then(() => {
          // 用户点击确认，执行删除操作
          let url = "chat/delete_friend";
          let data = {
            userId: currentUser.value?.userId,
            friendId: sourceData.friendId,
          };

          console.log("delete", data);

          apiService
            .post(url, data)
            .then((res) => {
              console.log(res.data);
              getFriendListByUserId(JwtService.getToken());
              ElMessage.success("Friend deleted successfully!");
            })
            .catch((err) => {
              console.log(err);
              ElMessage.error("Failed to delete friend.");
            });
        })
        .catch(() => {
          // 用户点击取消
          console.log("Delete action was canceled.");
          ElMessage.info("Delete action was canceled.");
        });
    };
    const showAddFriendModal=()=>{
      addModal.value?.show();
    }
    const  addFriend=(sourceData)=>{
      console.log(sourceData);
      let url="/chat/add_friend";
      let data={};
      data.userId=currentUser.value?.userId;
      data.friendId=sourceData.addUserId;
      apiService.post(url,data)
        .then(res=>{
          console.log(res);
          ElMessage.success("添加成功!");
        })
        .catch(err=>{
          console.log(err);
        })
    }
    getuserInfo(JwtService.getToken());
    //
    getFriendListByUserId(JwtService.getToken());//这里需要根据窗口来改

    // console.log("contacts"+JSON.stringify(contacts.value[0]));
    return {
      sourceModal,
      addModal,
      windowId,
      messages,
      messagesRef,
      newMessageText,
      addNewMessage,
      messagesInRef,
      messagesOutRef,
      contacts,
      isGroupChat,
      modifyInitData,
      getAssetPath,
      get_window_messages,
      showAddSourceModal,
      saveModifyNickName,
      deleteFriend,
      showAddFriendModal,
      addFriend,
    };
  },
});
</script>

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
            <button class="btn btn-primary">添加好友</button>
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
                      @click="windowId=item;console.log(windowId);get_window_messages();"
                      >{{ item.name }}</a
                    >
                    <div class="fw-semibold text-gray-500">
                      email:{{ item.email }}
                    </div>
                  </div>
                  <!--end::Details-->
                </div>
                <!--end::Details-->

                <!--begin::Lat seen-->
                <div class="d-flex flex-column align-items-end ms-2">
                  <span class="text-muted fs-7 mb-1">{{ item.time }}</span>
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
                  >{{windowId.name}}</a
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

interface KTMessage {
  type: string;
  name?: string;
  image: string;
  time: string;
  text: string;
}
interface ChatWindow{
  image?: string;
  name: string;
  email: string;
  time: string;
  color: string;
  id: string;
}
export default defineComponent({
  name: "private-chat",
  components: {
    MessageIn,
    MessageOut,
    Dropdown4,
  },
  setup() {
    const messagesRef = ref<null | HTMLElement>(null);
    const messagesInRef = ref<null | HTMLElement>(null);
    const messagesOutRef = ref<null | HTMLElement>(null);
    const windowId=ref(      {
      name: "hasaci",
      email: "10",
      time: "1 week",
      color: "danger",
      id:"1"
    });
    const route = useRoute();
    let contacts=ref<Array<ChatWindow>>([
      {
        name: "hasaci",
        email: "10",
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
    const changeToTime=function(send_date){
      let send_time=new Date(send_date);
      let now_time=new Date();

      // 计算时间差（毫秒）
      let time_diff = now_time - send_time;

      // 转换为天数并向下取整
      let days_diff = Math.floor(time_diff / (1000 * 60 * 60 * 24));

      return days_diff;
    }
    const getStaffName = async function(url, object) {
      try {
        const res = await apiService.post(url); // 使用 await 来等待异步操作
        console.log(res);
        // object.email = res.data[0].evaluate;
        object.email ="暂无";

        object.name = res.data[0].name;
        console.log(object);
      } catch (err) {
        console.log(err);
      }
    }
    const handleChatWindowData = async function(records) { // 将函数声明为 async
      let windows = [];

      for (let i of records) { // 使用 for...of 循环更适合异步操作
        let object = {};
        console.log(i);

        let begin_time = i.begin_date;
        object.time = changeToTime(begin_time) + "天前";
        object.color = "danger";
        object.name = "hasaci"; // 初始值
        object.email = "评价:10"; // 初始值
        object.id=i.id;
        let employee_number = i.employee_number;
        let url = "/chat/get_service_staff/" + employee_number;
        console.log("url:" + url);

        await getStaffName(url, object); // 使用 await 等待异步函数执行完毕
        console.log(JSON.stringify(object));
        windows.push(object); // 异步操作完成后再推入 windows 数组
        windowId.value=object;
      }

      contacts.value = windows; // 更新 contacts
      console.log("contacts after:", JSON.stringify(contacts.value));
    };
    const getChatWindowByUserId=function(userid){
      let url="/chat/get_chat_window/"+userid;
      console.log(url);
      apiService.post(url)
        .then(res=>{
          console.log(res);
          let records=res.data;
          handleChatWindowData(records);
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
      datas.sender="user";
      datas.send_time=StrTime(new Date(),"yyyy-mm-dd hh:nn:ss");

      datas.text=newMessageText.value;
      datas.message_id=windowId.value.id;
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
      // setTimeout(() => {
      //   messages.value.push({
      //     type: "in",
      //     name: "Ja Morant",
      //     image: getAssetPath("media/avatars/300-25.jpg"),
      //     time: "Just now",
      //     text: "Thank you for your awesome support!",
      //   });
      //
      //   setTimeout(() => {
      //     if (messagesRef.value) {
      //       messagesRef.value.scrollTop = messagesRef.value.scrollHeight;
      //     }
      //   }, 1);
      // }, 2000);
    };
    const handleMessage=function(records){
      let message=[];
      for(let record of records){
        let object={};
        console.log(record);
        if("user"==record.sender){
          object.type="out";
          object.name="you"
        }
        else{
          object.type="in";
          object.name=windowId.value.name;
        }
        object.image=getAssetPath("media/avatars/300-25.jpg");
        object.time=record.send_time;
        object.text=record.message;
        message.push(object);
      }
      messages.value=message;
    }
    const get_window_messages=function(){
      let url="/chat/get_window_message/"+windowId.value.id;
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

    //执行块
    getChatWindowByUserId("1");
    get_window_messages();
    console.log("contacts"+JSON.stringify(contacts.value[0]));
    return {
      windowId,
      messages,
      messagesRef,
      newMessageText,
      addNewMessage,
      messagesInRef,
      messagesOutRef,
      contacts,
      isGroupChat,
      getAssetPath,
      get_window_messages,
    };
  },
});
</script>

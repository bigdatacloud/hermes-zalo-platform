// Danh sách lệnh GHI của zca-js mà plugin không được gọi (dùng chung cho test giám sát nhóm + test xoá thành viên). Chỉ
// `removeUserFromGroup` được phép, và chỉ trong scripts/remove-member-core.js (tên cũ xoa-thanh-vien-core.js là stub).
const CAM = ["addUserToGroup", "removeUserFromGroup", "reviewPendingMemberRequest", "deleteMessage", "undo", "disperseGroup", "changeGroupOwner",
  "leaveGroup", "addGroupBlockedMember", "removeGroupBlockedMember", "updateGroupSettings", "addGroupDeputy", "removeGroupDeputy",
  "inviteUserToGroups", "joinGroupLink", "enableGroupLink", "disableGroupLink", "changeGroupName", "changeGroupAvatar"];
function phamLenhGhi(src) {
  return CAM.filter((f) => new RegExp(`\\b${f}\\b`).test(src));
}
module.exports = { CAM, phamLenhGhi };

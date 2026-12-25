/* Chép email đăng ký dùng thử */
const nutEmail = document.querySelector("#chep-email");
const trangThai = document.querySelector("#chep");
nutEmail.addEventListener("click", async () => {
  const email = nutEmail.dataset.email;
  try {
    await navigator.clipboard.writeText(email);
    trangThai.textContent = `Đã chép ${email}. Nhắn kèm mô tả shop hoặc website bạn muốn gắn bot.`;
  } catch {
    trangThai.textContent = `Email liên hệ: ${email}`;
  }
});

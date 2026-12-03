// Copy buttons: <button data-copy="text">
document.querySelectorAll("[data-copy]").forEach(function (b) {
  b.addEventListener("click", function () {
    var t = b.textContent;
    (navigator.clipboard ? navigator.clipboard.writeText(b.dataset.copy) : Promise.reject()).then(function () {
      b.textContent = "Copied"; setTimeout(function () { b.textContent = t; }, 1500);
    }, function () {});
  });
});

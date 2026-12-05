(function () {
    document.querySelectorAll('#id_full_name, #id_father_name, #id_mother_name').forEach(function (input) {
        input.style.textTransform = 'uppercase';
        input.addEventListener('input', function () {
            input.value = input.value.toUpperCase();
        });
    });
})();

(function (global) {
    const monthNames = [
        'বৈশাখ',
        'জ্যৈষ্ঠ',
        'আষাঢ়',
        'শ্রাবণ',
        'ভাদ্র',
        'আশ্বিন',
        'কার্তিক',
        'অগ্রহায়ণ',
        'পৌষ',
        'মাঘ',
        'ফাল্গুন',
        'চৈত্র'
    ];
    // Gregorian month/day boundaries for Bangladesh's revised Bangla calendar.
    const monthStarts = [
        { month: 0, day: 14, index: 9 },
        { month: 1, day: 13, index: 10 },
        { month: 2, day: 15, index: 11 },
        { month: 3, day: 14, index: 0 },
        { month: 4, day: 15, index: 1 },
        { month: 5, day: 15, index: 2 },
        { month: 6, day: 16, index: 3 },
        { month: 7, day: 16, index: 4 },
        { month: 8, day: 16, index: 5 },
        { month: 9, day: 16, index: 6 },
        { month: 10, day: 15, index: 7 },
        { month: 11, day: 15, index: 8 }
    ];

    function toBanglaNumber(value) {
        const digits = '০১২৩৪৫৬৭৮৯';
        return String(value).replace(/\d/g, function (digit) {
            return digits[Number(digit)];
        });
    }

    global.getBanglaCalendarDate = function (date) {
        let monthIndex = 8;
        let startMonth = 11;
        let startDay = 15;
        let startYear = date.getFullYear() - 1;
        const month = date.getMonth();
        const day = date.getDate();

        monthStarts.forEach(function (start) {
            if (month > start.month || (month === start.month && day >= start.day)) {
                monthIndex = start.index;
                startMonth = start.month;
                startDay = start.day;
                startYear = date.getFullYear();
            }
        });

        const dateNumber = Date.UTC(date.getFullYear(), month, day);
        const monthStartNumber = Date.UTC(startYear, startMonth, startDay);
        const banglaDay = Math.floor((dateNumber - monthStartNumber) / 86400000) + 1;
        let banglaYear = date.getFullYear() - 593;
        if (month < 3 || (month === 3 && day < 14)) {
            banglaYear -= 1;
        }

        return {
            day: toBanglaNumber(banglaDay),
            month: monthNames[monthIndex],
            year: toBanglaNumber(banglaYear)
        };
    };
})(window);
